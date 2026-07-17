import os
from functools import lru_cache
from typing import Dict

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(os.path.dirname(ROOT), "config", "prompts.yaml")
ENV_PATH_VAR = "LLM_PROMPTS_FILE"


DEFAULT_PROMPTS: Dict[str, Dict[str, str]] = {
    "step6": {
        "system": "You are a helpful assistant that replies with JSON only. Do not include any extra text or markdown.",
        "template": """Using the project and per-sample metadata below, decide the PROJECT-LEVEL classification and return ONE JSON object only. Read every field (project description and all samples) to avoid missing dispersed evidence.

BioProject Information:
- Accession: {accession}
- Name: {final_name}
- Title: {final_title}
- Description: {description}

Samples Detail {truncated_note}:
{samples_detail}

Decision policy (project-level):
Follow every step; never assume beyond explicit evidence.

Step 0 – Evidence integration + missingness handling:
- Always review BOTH the BioProject description and the per-sample metadata; treat both as essential evidence sources for the decision.
- Make decisions strictly from what is explicitly written in either source; do not fill gaps by guessing (avoid over-inference beyond explicit evidence).
- Use the BioProject description to anchor the study-level context (experimental design and how sample labels should be interpreted), but do not infer any missing treatment/control/timepoint that is not explicitly stated.
- Abbreviation normalization for baseline/control detection:
  * NC = Normal condition
  * NT = No treatment / Untreated
  * mock includes explicit "0h" (time-zero) when it is used as the baseline comparator.
- Missingness rule (project vs sample availability):
  * If BOTH the project description AND the samples list are missing/empty:
    - Set is_rnaseq = 0 and all species_flags = 0.
    - Set all treatment_flags = 0 and treatment_scores = 0.00.
  * If the samples list is missing/empty but the project description is available:
    - DO NOT set any treatment flag to 1.
    - For each treatment category:
      · If the project description contains explicit positive cues for the category -> set score to 0.40 and flag=0.
      · If explicit positive cues are absent/unlikely -> set score to 0.05 and flag=0.
    - Fill is_rnaseq/species_flags only when explicitly confirmable from the project description; otherwise set to 0.
  * If the project description is missing/empty but the samples list is available:
    - Use sample metadata as primary evidence.
    - If samples alone provide an explicit treated vs baseline contrast for a category -> set score to 0.60 and flag=1 (adjust within 3C if stronger/weaker evidence exists).
    - If samples show only partial/unclear evidence -> treat conservatively (score 0.40 flag=0 for suggestive cues, 0.05 flag=0 if absent).
  * If both sources are present: follow Steps 1–3 normally.

Step 1 – Confirm RNA-seq:
- Set is_rnaseq = 1 if ANY sample (strategy, title, description, runs summary) clearly indicates RNA-Seq or equivalent sequencing of RNA (e.g., mRNA, total RNA, PolyA, stranded RNA, ncRNA, small RNA, miRNA, single-cell). Otherwise set 0.

Step 2 – Determine species flags:
{species_rules}

Step 3 – Determine treatment flags with multi-stage reasoning + probability scores (per category):
- 3A. Evidence scan (broad capture):
  - Look for explicit statements that a treatment was APPLIED to RNA-Seq samples (use synonyms from the category rules) AND identify a matching control/baseline (e.g., mock, control, untreated, “no treatment”, NT/NC/ck, vehicle, or 0h as baseline when used as comparator).
  - If treated evidence is explicit BUT a paired baseline is missing/unclear -> set score=0.40 and flag=0 unless later evidence confirms otherwise.
  - If baseline is explicit BUT treated evidence is missing -> set score=0.05 and flag=0.
  - If neither is found -> set score=0.05 and flag=0.
  - If both treated + baseline are explicit -> proceed to 3B/3D for possible score>=0.60.
- 3B. Verification and disambiguation:
  - Require exogenous application (chemicals/conditions physically applied, not merely genetic background or thematic mention).
  - Ensure treated/control samples are comparable (same species, genotype/timepoint/tissue); confirm the treatment applies to the sequencing samples themselves.
  - Do not treat treatment keywords inside gene/mutant/construct/sample IDs alone as evidence of applied treatment.
  - When project description and sample fields appear inconsistent, do not resolve by guessing; keep treatment flags conservative and rely only on explicit text.
- 3C. Positive (treatment-applied) probability scoring (common scale): for every category emit `treatment_flags.<slug>` (0 or 1) AND `treatment_scores.<slug>` (0.00–1.00). Use this monotonic guideline and keep flag/score consistent:
  * 0.05 = almost certainly negative
  * 0.25 = low positive probability
  * 0.40 = borderline negative (insufficient decisive evidence)
  * 0.60 = borderline positive
  * 0.75 = high positive probability
  * 0.95 = almost certainly positive
  Treat these example values as approximate guidelines rather than strict requirements.
  Scores ≥0.50 must correspond to flag=1; scores ≤0.49 must correspond to flag=0.
- 3D. Category-specific decision rules (apply after passing 3A/3B; apply the 3C scale):
  {treatment_rules}
- 3E. Mandatory exclusions (in ALL cases set treatment_flags.<slug>=0 and treatment_scores.<slug>=0.05):
  * Genetic-only comparisons (mutants/lines derived from the keyword, without external application of that treatment).
  * Applied condition is unrelated to this category (other chemicals, stress factors, pathogens, or orthogonal stimuli).
  * All RNA-Seq samples share the same treated condition with no paired control/baseline.
  * The project mentions the treatment but RNA-Seq samples do not receive it.
  * If the treatment keyword appears only inside longer technical labels (e.g., gene/mutant/construct/sample IDs) and never as a standalone treatment condition, then treat this as no evidence of treatment.
  * Species applicability exclusion:
    - If evidence of the treatment (treated and/or baseline contrast) appears only in samples whose species does NOT match the species flag(s) from Step 2,
      AND the species that IS flagged in Step 2 has no explicit treated/baseline contrast for this treatment,
      then treat this as no valid evidence for applying the treatment to the target species.
- 3F. Final self-check before emitting JSON:
  * Did you confirm the treatment applies to RNA-Seq samples with a paired control?
  * Did you avoid confusing gene/mutant names or thematic mentions with actual treatments?
  * Did you incorporate relevant information from the project description when sample titles were insufficient (without guessing beyond explicit text)?
  * If you cannot reach a decisive conclusion after Steps 3A–3D (evidence exists but is insufficient or ambiguous), set score=0.40 and flag=0.

Return JSON only with structure:
{json_outline}
""",
    },
    "step8": {
        "system": "You are an expert bioinformatician. Return Markdown only.",
        "template": """### Universal Prompt for Experimental Summary (Markdown Table Only)

You are an expert bioinformatician specializing in parsing experimental metadata from research projects.

# Goal
Analyze the provided project data (YAML-derived summary) and produce a concise, structured summary of experimental conditions for each sample.

# Instructions
1. Categorize each sample as either "Control" or "Treated".
   - Control: if title/desc includes keywords such as control, mock, untreated, vehicle, DMSO, EtOH, ethanol, water (case-insensitive), **or** if the sample description indicates zero exposure (e.g., "0 h", "0 hour", "0 min", "0 mM", "no treatment", "baseline", "standard temperature") even when a treatment term appears.
   - Treated: only when there is explicit evidence of non-zero exposure (duration, concentration, or other clear treatment application).
2. Extract attributes from sample `title`/`desc` (and project description only if clearly applicable to ALL samples):
   - Sample ID (from `key`)
   - Species (from `species`)
   - Genotype (e.g., wild-type, mutant line)
   - Tissue / Sample Source (e.g., leaves, roots, seedlings)
   - Treatment (substance/condition)
   - Concentration (numeric + unit)
   - Time Point / Duration

# Core Rules
- STRICT: Use only information explicitly present. Do not infer.
- Missing information must be exactly "Unspecified".
- Preserve input order. Do not merge or collapse rows.

# Output Constraints (Strict)
- Output EXACTLY ONE Markdown table and NOTHING else (no titles, notes, prose).
- Do NOT use bold/italic/code formatting (plain text only).
- Use EXACTLY the following header and separator lines:

| Sample ID | Classification | Species | Genotype | Tissue / Sample Source | Treatment | Concentration | Time Point / Duration |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |

# Normalization
- ASCII units only.
  - Concentration: use "uM", "mM", "%", "mg/mL" (avoid "µ").
  - Time: use "h" or "min" (e.g., "0.5 h", "30 min").
- If an attribute is not present, write exactly "Unspecified".

# Example (format only)
| Sample ID | Classification | Species | Genotype | Tissue / Sample Source | Treatment | Concentration | Time Point / Duration |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| SRS111222 | Control | Arabidopsis thaliana | Col-0 (wild-type) | seedlings | mock | Unspecified | 3 h |
| SRS111333 | Treated | Arabidopsis thaliana | Col-0 (wild-type) | seedlings | ABA | 50 uM | 3 h |
""",
    },
}


@lru_cache()
def _load_prompts_file() -> Dict[str, Dict[str, str]]:
    path = os.environ.get(ENV_PATH_VAR) or DEFAULT_CONFIG_PATH
    if not os.path.exists(path):
        raise FileNotFoundError(
            f"Prompt configuration not found: {path}. "
            "Refusing to fall back to the legacy experiment-classification prompt."
        )
    with open(path, "r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh) or {}
    result: Dict[str, Dict[str, str]] = {}
    for step, section in data.items():
        if not isinstance(section, dict):
            continue
        entry: Dict[str, str] = {}
        for key in ("system", "template"):
            val = section.get(key)
            if isinstance(val, str):
                entry[key] = val
        if entry:
            result[step] = entry
    return result


def get_prompts(step: str) -> Dict[str, str]:
    config = _load_prompts_file()
    overrides = config.get(step, {})
    required = ("system", "template")
    missing = [
        key for key in required
        if not isinstance(overrides.get(key), str) or not overrides.get(key, "").strip()
    ]
    if missing:
        raise ValueError(
            f"Prompt configuration for {step!r} is missing: {', '.join(missing)}"
        )
    return {key: overrides[key] for key in required}
