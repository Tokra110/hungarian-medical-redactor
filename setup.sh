#!/usr/bin/env bash
set -e

cd "$(dirname "$0")"

echo "Creating virtual environment..."
"python$(cat .python-version)" -m venv .venv
source .venv/bin/activate

echo "Installing dependencies..."
python -m pip install --upgrade pip
python -m pip install -r requirements.txt

echo "Checking for forbidden packages..."
python scripts/check_dependencies.py

echo "Checking the model files..."
python - <<'PY'
from medical_redactor_onnx.download import load_model_specs, missing_files

for spec in load_model_specs():
    state = "not installed, the app downloads it" if missing_files(spec) else "installed"
    print(f"  {spec.name}: {state}")
PY

echo ""
echo "Setup complete. Run the app with:"
echo "  cd $(pwd)"
echo "  source .venv/bin/activate"
echo "  python main.py"
