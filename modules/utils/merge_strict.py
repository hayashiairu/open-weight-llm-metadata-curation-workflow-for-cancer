import csv
from typing import Dict
from .sanitize import sanitize_text


def load_strict_compact(path: str) -> Dict[str, Dict[str, str]]:
    mp: Dict[str, Dict[str, str]] = {}
    if not path:
        return mp
    with open(path, 'r', encoding='utf-8') as f:
        reader = csv.DictReader(f, delimiter='\t')
        for row in reader:
            acc = sanitize_text(row.get('Accession', ''))
            proj = sanitize_text(row.get('Project_Acc', ''))
            key = acc or proj
            if not key:
                continue
            mp[key] = {k: sanitize_text(v) for k, v in row.items()}
    return mp


def integrate_project_block(project: dict, strict_row: Dict[str, str]) -> dict:
    """Merge strict query fields into project.bioproject non-destructively.

    - 既存の project.bioproject の値を優先し、strict側に非空の値がある場合のみ上書き。
    - 空文字は書き込まない（情報の消失を防ぐ）。
    """
    biop = (project.get('bioproject') or {}).copy()

    def put(key: str, value: str):
        v = sanitize_text(value or '')
        if v:  # 非空のときのみ上書き
            biop[key] = v

    put('accession', strict_row.get('Accession', ''))
    put('title', strict_row.get('Title', ''))
    put('description', strict_row.get('Description', ''))
    put('organism', strict_row.get('Organism_Name', ''))
    put('data_type', strict_row.get('Project_Data_Type', ''))
    put('method_type', strict_row.get('Project_MethodType', ''))
    put('submitter_organization', strict_row.get('Submitter_Organization', ''))
    put('registration_date', strict_row.get('Registration_Date', ''))
    put('center', strict_row.get('Center', ''))
    put('center_id', strict_row.get('CenterID', ''))
    put('name', strict_row.get('Name', ''))
    put('archive', strict_row.get('Archive', ''))
    put('access', strict_row.get('Access', ''))

    project['bioproject'] = biop
    project['source_strict_query'] = '1'
    return project
