## Reqs. en raiz crear csv "inputs_cods_eh.csv" y colocar valores con salto de linea.
## Variables de entorno necesarias: JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN
##
## Ejecutar:
## python jira-get-info.py inputs_cods_eh.csv

import argparse
import csv
import os
import sys
from pathlib import Path
from typing import List, Dict, Any, Optional
from datetime import datetime

import requests


class JiraConfigError(Exception):
    """Error raised when Jira configuration is invalid or incomplete."""
    pass


class JiraClient:
    """
    Búsqueda de issues y descarga de adjuntos.
    """

    def __init__(self, base_url: str, email: str, api_token: str) -> None:
        if not base_url or not email or not api_token:
            raise JiraConfigError(
                "Faltan variables de entorno JIRA_BASE_URL, JIRA_EMAIL o JIRA_API_TOKEN."
            )

        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.auth = (email, api_token)
        self.session.headers.update({"Accept": "application/json"})

    def search_issues_by_customfield(
        self,
        customfield_id: str,
        value: str,
        fields: Optional[List[str]] = None,
        max_results: int = 50,
    ) -> List[Dict[str, Any]]:
        """
        Busca issues en Jira donde customfield_id contenga 'value' usando JQL.

        :param customfield_id: Ej. "customfield_10610"
        :param value: Texto a buscar dentro de ese campo
        :param fields: Lista de campos a solicitar (ej. ["key", "attachment"])
        :param max_results: Tamaño de página para la API de búsqueda
        :return: Lista de issues devueltos por la API
        """
        jql = f'{customfield_id} ~ "{value}"'

        params = {
            "jql": jql,
            "startAt": 0,
            "maxResults": max_results,
        }

        if fields:
            params["fields"] = ",".join(fields)

        issues: List[Dict[str, Any]] = []

        while True:
            response = self.session.get(f"{self.base_url}/rest/api/3/search/jql", params=params)
            try:
                response.raise_for_status()
            except requests.HTTPError as e:
                print(f"Error al buscar issues para valor '{value}': {e}", file=sys.stderr)
                print(f"Respuesta: {response.text}", file=sys.stderr)
                break

            data = response.json()
            batch = data.get("issues", [])
            issues.extend(batch)

            start_at = data.get("startAt", 0)
            total = data.get("total", 0)
            returned = len(batch)

            if start_at + returned >= total or returned == 0:
                break

            params["startAt"] = start_at + returned

        return issues

    def download_attachment(self, attachment_url: str, dest_path: Path, expected_size: int) -> None:
        """
        Descarga un adjunto desde su URL 'content' y lo guarda en dest_path.

        :param attachment_url: URL del campo 'content' del attachment
        :param dest_path: Ruta completa del archivo de destino
        """
        dest_path.parent.mkdir(parents=True, exist_ok=True)

        with self.session.get(attachment_url, stream=True) as resp:
            try:
                resp.raise_for_status()
            except requests.HTTPError as e:
                print(f"Error al descargar '{attachment_url}': {e}", file=sys.stderr)
                print(f"Respuesta: {resp.text}", file=sys.stderr)
                return

            with open(dest_path, "wb") as f:
                for chunk in resp.iter_content(chunk_size=8192):
                    if chunk:
                        f.write(chunk)

        print(f"Descargado: {dest_path}")


def read_values_from_csv(csv_path: Path) -> List[str]:
    """
    Lee un archivo CSV y devuelve una lista de valores de texto.
    Asume que cada fila contiene el valor en la primera columna.

    :param csv_path: Ruta al archivo CSV
    :return: Lista de valores (strings) no vacíos
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"No se encontró el archivo CSV: {csv_path}")

    values: List[str] = []

    with csv_path.open(mode="r", encoding="utf-8-sig", newline="") as f:
        reader = csv.reader(f)
        for row in reader:
            if not row:
                continue
            value = row[0].strip()
            if value:
                values.append(value)

    return values


def process_values_from_csv(
    csv_file: str,
    customfield_id: str = "customfield_10610",
    download_base_dir: Optional[Path] = None,
) -> None:
    """
    Flujo principal:
      1. Lee valores desde un CSV.
      2. Por cada valor, busca issues por customfield.
      3. Para cada issue, descarga los adjuntos .zip en una carpeta con nombre = key del issue.

    :param csv_file: Nombre del archivo CSV (ej. "inputs_cods_eh.csv")
    :param customfield_id: ID del campo custom en Jira (por defecto customfield_10610)
    :param download_base_dir: Carpeta base donde se crearán las subcarpetas por issue key
    """
    base_url = os.getenv("JIRA_BASE_URL")
    email = os.getenv("JIRA_EMAIL")
    api_token = os.getenv("JIRA_API_TOKEN")

    client = JiraClient(base_url=base_url, email=email, api_token=api_token)

    csv_path = Path(csv_file)
    values = read_values_from_csv(csv_path)

    if not values:
        print(f"No se encontraron valores en el CSV: {csv_file}")
        return
    
    missing_values: List[str] = []
    found_values: List[str] = []

    if download_base_dir is None:
        download_base_dir = Path.cwd()

    print(f"Base URL Jira: {base_url}")
    print(f"Archivo CSV: {csv_file}")
    print(f"Valores leídos: {values}")
    print(f"Carpeta base de descargas: {download_base_dir}")

    for value in values:
        print(f"\nProcesando valor: {value}")
        issues = client.search_issues_by_customfield(
            customfield_id=customfield_id,
            value=value,
            fields=["key", "attachment"],
        )

        if not issues:
            print(f"No se encontraron issues para el valor '{value}'.")
            missing_values.append(value)
            continue
        else:
            found_values.append(value)

        for issue in issues:
            issue_key = issue.get("key")
            if not issue_key:
                continue

            fields = issue.get("fields", {})
            attachments = fields.get("attachment", []) or []

            if not attachments:
                print(f"Issue {issue_key} no tiene adjuntos.")
                continue

            # Nueva carpeta con formato: VUL-325 (EH-TRI-00316)
            results_dir = download_base_dir / "results"
            results_dir.mkdir(parents=True, exist_ok=True)

            folder_name = f"{issue_key} ({value})"
            issue_dir = results_dir / folder_name



            for att in attachments:
                filename = att.get("filename", "").strip()
                content_url = att.get("content")

                if not filename or not content_url:
                    continue

                # Solo archivos .zip (insensible a mayúsculas/minúsculas)
                if not filename.lower().endswith(".zip"):
                    continue

                dest_path = issue_dir / filename
                expected_size = att.get("size", 0)  # tamaño reportado por Jira

                print(f"Procesando adjunto .zip de issue {issue_key}: {filename}")
                client.download_attachment(content_url, dest_path, expected_size)

    # Crear carpeta de reportes
    reports_dir = download_base_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)

    # Reporte de códigos sin información
    if missing_values:
        today_str = datetime.now().strftime("%Y%m%d-%H%M")
        output_name = f"cods-without-info-{today_str}.csv"
        output_path = reports_dir / output_name

        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["value"])
            for v in missing_values:
                writer.writerow([v])

        print(f"\nCreated missing-values report: {output_path}")
    else:
        print("\nAll codes from CSV had associated issues.")

    # Reporte de códigos con información
    if found_values:
        today_str = datetime.now().strftime("%Y%m%d-%H%M")
        output_name = f"cods-with-info-{today_str}.csv"
        output_path = reports_dir / output_name

        with output_path.open("w", encoding="utf-8", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["value"])
            for v in found_values:
                writer.writerow([v])

        print(f"Created success-values report: {output_path}")
    else:
        print("\nNo codes had associated issues.")



def parse_args(argv: List[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=(
            "Lee un CSV con valores de texto, busca issues en Jira por customfield_10610 "
            "y descarga los adjuntos .zip en carpetas por key del issue."
        )
    )
    parser.add_argument(
        "csv_file",
        help='Nombre del archivo CSV de entrada, por ejemplo "inputs_cods_eh.csv".',
    )
    parser.add_argument(
        "--customfield-id",
        default="customfield_10610",
        help='ID del campo custom de Jira (por defecto: "customfield_10610").',
    )
    parser.add_argument(
        "--download-dir",
        default=".",
        help="Carpeta base donde se descargarán los adjuntos (por defecto: directorio actual).",
    )
    return parser.parse_args(argv)


def main(argv: List[str]) -> None:
    args = parse_args(argv)

    download_base_dir = Path(args.download_dir).resolve()

    try:
        process_values_from_csv(
            csv_file=args.csv_file,
            customfield_id=args.customfield_id,
            download_base_dir=download_base_dir,
        )
    except JiraConfigError as e:
        print(f"Error de configuración de Jira: {e}", file=sys.stderr)
        sys.exit(1)
    except FileNotFoundError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)
    except Exception as e:
        print(f"Error inesperado: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main(sys.argv[1:])
