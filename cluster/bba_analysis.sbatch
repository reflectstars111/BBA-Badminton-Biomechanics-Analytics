#!/usr/bin/env bash
#SBATCH --job-name=bba-analysis
#SBATCH --account=liyansheng
#SBATCH --partition=a100x4
#SBATCH --gres=gpu:2
#SBATCH --cpus-per-task=16
#SBATCH --mem=60G
#SBATCH --time=1-00:00:00
#SBATCH --output=/project/yuqi/BBA/logs/slurm-%j.out
#SBATCH --error=/project/yuqi/BBA/logs/slurm-%j.err
set -euo pipefail

REQUEST_PATH="$1"
PROJECT_ROOT="/project/yuqi/BBA"
cd "$PROJECT_ROOT"
mkdir -p "$PROJECT_ROOT/logs"
export PYTHONNOUSERSITE=1
export BBA_CLUSTER_MODE=1
export PYTHONPATH="$PROJECT_ROOT/badmintondataprocess/src:${PYTHONPATH:-}"
exec /project/yuqi/envs/qwen-vl-venv/bin/python -m badminton_data_process.webui.cluster_worker "$REQUEST_PATH"
