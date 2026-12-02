#!/usr/bin/env bash
#SBATCH --job-name=bba-a100-check
#SBATCH --account=liyansheng
#SBATCH --partition=a100x4
#SBATCH --gres=gpu:2
#SBATCH --cpus-per-task=2
#SBATCH --mem=8G
#SBATCH --time=00:10:00
#SBATCH --output=/project/yuqi/BBA/logs/a100-check-%j.out
#SBATCH --error=/project/yuqi/BBA/logs/a100-check-%j.err
set -euo pipefail

PROJECT_ROOT="/project/yuqi/BBA"
PYTHON="/project/yuqi/envs/qwen-vl-venv/bin/python"
cd "$PROJECT_ROOT"

echo "HOST=$(hostname)"
echo "PROJECT_ROOT=$PROJECT_ROOT"
nvidia-smi --query-gpu=name,memory.total --format=csv,noheader
GPU_COUNT="$(nvidia-smi --query-gpu=name --format=csv,noheader | wc -l)"
if [[ "$GPU_COUNT" -ne 2 ]]; then
    echo "Expected two allocated GPUs, found $GPU_COUNT" >&2
    exit 1
fi
nvidia-smi --query-gpu=name --format=csv,noheader | grep -q 'A100'

"$PYTHON" -m compileall -q badmintondataprocess/src/badminton_data_process
PYTHONPATH=badmintondataprocess/src "$PYTHON" -c "import cv2, numpy, scipy, torch; print('python_imports=ok'); print('cuda=', torch.cuda.is_available()); from badminton_data_process.calibration.reference import COURT_LENGTH_M; print('court_length_m=', COURT_LENGTH_M)"
echo "A100_DEPLOY_CHECK_OK"
