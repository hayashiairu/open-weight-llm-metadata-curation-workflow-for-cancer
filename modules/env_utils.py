import os

try:
    from dotenv import load_dotenv
except Exception:
    load_dotenv = None


def load_dotenv_if_present(root_dir: str) -> None:
    if not root_dir:
        return
    dotenv_path = os.path.join(root_dir, '.env')
    if not os.path.exists(dotenv_path):
        return
    if load_dotenv is None:
        print('[WARN] .env found but python-dotenv is not installed; skipping .env load')
        return
    load_dotenv(dotenv_path, override=False)
