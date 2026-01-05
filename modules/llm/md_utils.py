TABLE_HEADER = (
    "| Sample ID | Classification | Species | Genotype | Tissue / Sample Source | Treatment | Concentration | Time Point / Duration |\n"
    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |\n"
)


def normalize_llm_table(md: str) -> str:
    """Normalize LLM output to a single Markdown table with fixed header.

    - Trim whitespace
    - Remove fenced code markers and bold markers
    - Prepend TABLE_HEADER if not already present
    """
    text = (md or "").strip()
    if text.startswith("```") and text.endswith("```"):
        text = text.strip('`').strip()
    text = text.replace("**", "")
    if not text.startswith("| Sample ID |"):
        text = TABLE_HEADER + text
    return text.strip() + "\n"

