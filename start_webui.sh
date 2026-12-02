#!/usr/bin/env bash
set -euo pipefail

BBA_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BBA_PYTHON="${BBA_PYTHON:-${BBA_ROOT}/venv/bin/python}"
if [[ ! -x "${BBA_PYTHON}" ]]; then
    echo "Python runtime not found: ${BBA_PYTHON}. Set BBA_PYTHON to the complete GPU runtime." >&2
    exit 1
fi

cd "${BBA_ROOT}/badmintondataprocess"
export PYTHONPATH="${PWD}/src${PYTHONPATH:+:${PYTHONPATH}}"
export PYTHONUNBUFFERED=1
export MPLBACKEND=Agg
export GRADIO_ANALYTICS_ENABLED=False
"${BBA_PYTHON}" -c 'import torch, onnxruntime, rtmlib; assert torch.cuda.is_available(), "CUDA PyTorch unavailable"; assert "CUDAExecutionProvider" in onnxruntime.get_available_providers(), "ONNX Runtime CUDA provider unavailable"'
exec "${BBA_PYTHON}" -m badminton_data_process.cli webui \
    --host "${BBA_HOST:-0.0.0.0}" --port "${BBA_PORT:-7860}" --no-browser "$@"
