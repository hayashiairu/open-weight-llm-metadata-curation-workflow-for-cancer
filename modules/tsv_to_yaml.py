#!/usr/bin/env python3
import argparse
import csv
import glob
import os
import re
import sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), 'utils'))
try:
    from utils.sanitize import sanitize_text  # type: ignore
except Exception:
    # fallback when relative import differs
    from modules.utils.sanitize import sanitize_text  # type: ignore
from collections import defaultdict, OrderedDict


def safe_get(row: dict, key: str) -> str:
    value = row.get(key, "")
    return value if value is not None else ""


def unique_or_none(values):
    uniq = {v for v in values if v not in (None, "")}
    if len(uniq) == 1:
        return next(iter(uniq))
    return None


def join_instrument(platform_values, model_values):
    platform = unique_or_none(platform_values)
    model = unique_or_none(model_values)
    if model and platform:
        # Prefer model only if platform is redundant like ILLUMINA
        return model if platform.upper() == "ILLUMINA" else f"{platform} {model}"
    if model:
        return model
    if platform:
        return platform
    return None


LANE_RE = re.compile(r"\bL00([1-9])\b", re.IGNORECASE)


# Human clinical/sample attributes that should be preserved for LLM curation.
# Source prefixes such as "ena." and "sra." are removed only for matching;
# the original column name is retained in the output for traceability.
CLINICAL_ATTRIBUTE_NAMES = {
    # Patient/donor pairing
    "patient",
    "patient_id",
    "patientid",
    "donor",
    "donor_id",
    "donorid",
    "subject",
    "subject_id",
    "subjectid",
    "host_subject_id",
    "participant",
    "participant_id",
    "participantid",
    "individual",
    "individual_id",
    "individualid",
    "case_id",

    # Primary material/source
    "source_name",
    "specimen",
    "specimen_type",
    "tissue",
    "tissue_type",
    "cell_type",
    "sample_type",
    "cell_line",
    "primary_site",

    # Disease and tumor/normal status
    "disease",
    "disease_status",
    "host_disease",
    "host_status",
    "phenotype",
    "health_state",
    "tumor_normal",
    "tumour_normal",
    "tumor_normal_status",
    "tumour_normal_status",
    "histological_type",

    # Clinical treatment history
    "treatment",
    "treatment_protocol",
    "prior_treatment",
    "pretreatment",
    "therapy",
    "therapy_status",
    "chemotherapy",
    "radiotherapy",
}


def normalize_attribute_name(column_name: str) -> str:
    """Normalize a source column name only for allow-list matching."""
    name = str(column_name or "").strip().lower()

    if name.startswith("ena.") or name.startswith("sra."):
        name = name.split(".", 1)[1]

    name = re.sub(r"[^a-z0-9]+", "_", name)
    return name.strip("_")


def collect_clinical_attributes(group_rows: list) -> OrderedDict:
    """Collect relevant clinical values without inferring or merging identities."""
    attributes = OrderedDict()

    column_names = sorted({
        column
        for row in group_rows
        for column in row.keys()
        if column
    })

    for original_column in column_names:
        normalized = normalize_attribute_name(original_column)
        if normalized not in CLINICAL_ATTRIBUTE_NAMES:
            continue

        values = []
        for row in group_rows:
            raw_value = row.get(original_column, "")
            value = sanitize_text(str(raw_value or "")).strip()
            if value and value not in values:
                values.append(value)

        if values:
            # Retain conflicting/variable values instead of guessing that
            # different identifiers or descriptions refer to the same entity.
            attributes[original_column] = "; ".join(values)

    return attributes


def detect_lanes(texts):
    lanes = set()
    for t in texts:
        if not t:
            continue
        for m in LANE_RE.finditer(t):
            lanes.add(m.group(1))
    return len(lanes)


def pick_first_nonempty(strings):
    for s in strings:
        if s and str(s).strip():
            return s
    return None


def norm_tags_from_text(text: str) -> set:
    # (removed) Tag detection logic intentionally disabled.
    return set()


def decide_sample_key(row: dict) -> str:
    return pick_first_nonempty([
        safe_get(row, "secondary_sample_accession"),
        safe_get(row, "sample_accession"),
        safe_get(row, "ena.sample_alias"),
        safe_get(row, "sample_name"),
    ])


def escape_yaml_scalar(s: str) -> str:
    if s is None:
        return "null"
    s = sanitize_text(str(s))
    if s == "":
        return ""  # caller should skip empty fields
    # Quote if contains colon, hash, leading/trailing spaces, or special chars
    if re.search(r"[:#\-]|^\s|\s$|\\|\"", s):
        # Escape quotes
        return '"' + s.replace('"', '\\"') + '"'
    return s


def emit_yaml(project: dict, samples: list) -> str:
    # Promote lib_protocol to project if common across samples
    lib_values = [s.get("lib_protocol") for s in samples if s.get("lib_protocol")]
    promoted_lib = None
    if lib_values:
        uniq_vals = {v for v in lib_values}
        if len(uniq_vals) == 1:
            promoted_lib = next(iter(uniq_vals))
            project["lib_protocol"] = promoted_lib
            # remove redundant per-sample copies
            for s in samples:
                if s.get("lib_protocol") == promoted_lib:
                    s.pop("lib_protocol", None)
    lines = []
    lines.append("project:")
    for k in ["project_id", "study_accession", "study_title", "center_name", "instrument", "library_layout", "library_selection", "lib_protocol"]:
        v = project.get(k)
        if v:
            lines.append(f"  {k}: {escape_yaml_scalar(v)}")
    lines.append("samples:")
    for s in samples:
        lines.append("  - key: " + escape_yaml_scalar(s.get("key")))
        for sk in [
            "species",
            "strategy",
            "title",
            "alias",
            "desc",
            "lib_protocol",
            "lib_name",
            "runs_summary",
        ]:
            v = s.get(sk)
            if v:
                lines.append(f"    {sk}: {escape_yaml_scalar(v)}")
        clinical_attributes = s.get("clinical_attributes", {})
        if clinical_attributes:
            lines.append("    clinical_attributes:")
            for attribute_name, attribute_value in clinical_attributes.items():
                yaml_key = escape_yaml_scalar(attribute_name)
                yaml_value = escape_yaml_scalar(attribute_value)
                lines.append(f"      {yaml_key}: {yaml_value}")
        # extra map (block style)
        extra = s.get("extra", {})
        if any(extra.get(k) for k in ("dev_stage", "cultivar", "ecotype")):
            lines.append("    extra:")
            for ek in ("dev_stage", "cultivar", "ecotype"):
                ev = extra.get(ek)
                if ev:
                    lines.append(f"      {ek}: {escape_yaml_scalar(ev)}")
        # tags list
        tags = s.get("tags", [])
        if tags:
            lines.append("    tags: [" + ", ".join(escape_yaml_scalar(t) for t in tags) + "]")
    return "\n".join(lines) + "\n"


def build_project_block(rows: list, project_id: str) -> dict:
    # Prefer ENA study accession when提供 (secondary_study_accession), fallback to study_accession
    study_accession = unique_or_none([safe_get(r, "secondary_study_accession") for r in rows]) or \
                      unique_or_none([safe_get(r, "study_accession") for r in rows])
    study_title = unique_or_none([safe_get(r, "ena.study_title") for r in rows])
    center_name = unique_or_none([safe_get(r, "center_name") for r in rows])
    instrument = join_instrument(
        [safe_get(r, "instrument_platform") for r in rows],
        [safe_get(r, "instrument_model") for r in rows],
    )
    library_layout = unique_or_none([safe_get(r, "library_layout") for r in rows])
    library_selection = unique_or_none([safe_get(r, "library_selection") for r in rows])

    proj = OrderedDict()
    proj["project_id"] = project_id
    if study_accession:
        proj["study_accession"] = study_accession
    if study_title:
        proj["study_title"] = study_title
    if center_name:
        proj["center_name"] = center_name
    if instrument:
        proj["instrument"] = instrument
    if library_layout:
        proj["library_layout"] = library_layout
    if library_selection:
        proj["library_selection"] = library_selection
    return proj


def make_sample_entry(key: str, group_rows: list) -> dict:
    # representative row for simple fields
    rep = group_rows[0]
    species = None
    sci = pick_first_nonempty([safe_get(r, "scientific_name") for r in group_rows])
    tax = pick_first_nonempty([safe_get(r, "tax_id") for r in group_rows])
    if sci and tax:
        species = f"{sci} ({tax})"
    elif sci:
        species = sci

    strategy = unique_or_none([safe_get(r, "library_strategy") for r in group_rows]) or safe_get(rep, "library_strategy")

    title = pick_first_nonempty([
        pick_first_nonempty([safe_get(r, "ena.sample_title") for r in group_rows]),
        pick_first_nonempty([safe_get(r, "ena.sample_description") for r in group_rows]),
        pick_first_nonempty([safe_get(r, "ena.sample_alias") for r in group_rows]),
        pick_first_nonempty([safe_get(r, "ena.run_alias") for r in group_rows]),
    ])

    alias = pick_first_nonempty([safe_get(r, "ena.sample_alias") for r in group_rows])
    desc = pick_first_nonempty([safe_get(r, "ena.sample_description") for r in group_rows])
    lib_protocol = pick_first_nonempty([safe_get(r, "ena.library_construction_protocol") for r in group_rows])
    lib_name = pick_first_nonempty([safe_get(r, "ena.library_name") for r in group_rows])

    # lanes / runs summary
    lane_texts = []
    for r in group_rows:
        lane_texts.extend([
            safe_get(r, "ena.run_alias"),
            safe_get(r, "ena.sample_title"),
            safe_get(r, "ena.sample_description"),
        ])
    lane_count = detect_lanes(lane_texts)
    run_count = len(group_rows)
    if lane_count > 0:
        runs_summary = f"{lane_count} lanes"
    else:
        runs_summary = f"{run_count} run" if run_count == 1 else f"{run_count} runs"


    extra = {
        "dev_stage": pick_first_nonempty([safe_get(r, "ena.dev_stage") for r in group_rows]),
        "cultivar": pick_first_nonempty([safe_get(r, "ena.cultivar") for r in group_rows]),
        "ecotype": pick_first_nonempty([safe_get(r, "ena.ecotype") for r in group_rows]),
    }
    clinical_attributes = collect_clinical_attributes(group_rows)

    sample = OrderedDict()
    sample["key"] = key
    if species:
        sample["species"] = species
    if strategy:
        sample["strategy"] = strategy
    if title:
        sample["title"] = title
    if alias:
        sample["alias"] = alias
    if desc:
        sample["desc"] = desc
    if lib_protocol:
        sample["lib_protocol"] = lib_protocol
    if lib_name:
        sample["lib_name"] = lib_name
    if runs_summary:
        sample["runs_summary"] = runs_summary
    if clinical_attributes:
        sample["clinical_attributes"] = clinical_attributes
    sample["extra"] = extra
    # tags detection removed
    return sample


def process_tsv(tsv_path: str) -> str:
    # Read rows
    with open(tsv_path, newline="") as f:
        reader = csv.DictReader(f, delimiter="\t")
        rows = [r for r in reader]

    # Determine project_id; prefer explicit column, else derive from path
    project_id = None
    if rows:
        project_id = safe_get(rows[0], "bioproject_accession") or None
    if not project_id:
        base = os.path.basename(tsv_path)
        m = re.match(r"^(.*)_combined\.tsv$", base)
        project_id = m.group(1) if m else base

    # Build project block
    project = build_project_block(rows, project_id)

    # Group by sample key
    groups = defaultdict(list)
    for r in rows:
        key = decide_sample_key(r)
        if not key:
            # fallback to run_accession (worst case)
            key = safe_get(r, "sample_accession") or safe_get(r, "run_accession") or "UNKNOWN"
        groups[key].append(r)

    # Build samples list
    samples = []
    for key, group_rows in sorted(groups.items(), key=lambda kv: kv[0]):
        samples.append(make_sample_entry(key, group_rows))

    # Emit YAML-like text
    return emit_yaml(project, samples)


def main():
    ap = argparse.ArgumentParser(description="Convert *_combined.tsv to YAML-like summary")
    ap.add_argument("--input-dir", required=True, help="Directory containing project subdirs with *_combined.tsv")
    ap.add_argument("--output-dir", required=True, help="Directory to write YAML outputs")
    ap.add_argument("--overwrite", action="store_true", help="Overwrite existing outputs")
    args = ap.parse_args()

    os.makedirs(args.output_dir, exist_ok=True)

    tsv_paths = sorted(glob.glob(os.path.join(args.input_dir, "*", "*_combined.tsv")))
    if not tsv_paths:
        raise SystemExit("No *_combined.tsv found under " + args.input_dir)

    written = []
    for tsv_path in tsv_paths:
        yaml_text = process_tsv(tsv_path)
        base = os.path.basename(tsv_path)
        project_id = re.sub(r"_combined\.tsv$", "", base)
        out_path = os.path.join(args.output_dir, f"{project_id}.yaml")
        if os.path.exists(out_path) and not args.overwrite:
            raise SystemExit(f"Output exists: {out_path} (use --overwrite)")
        with open(out_path, "w") as wf:
            wf.write(yaml_text)
        written.append(out_path)

    print("Wrote:")
    for p in written:
        print(p)


if __name__ == "__main__":
    main()

