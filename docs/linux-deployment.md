# Linux GPU deployment

Run `bash start_webui.sh` from the repository root. The launcher uses
`venv/bin/python`, not the incomplete legacy `.venv` environment. Override
`BBA_PYTHON` with an absolute interpreter path for other installations.
`BBA_HOST` and `BBA_PORT` default to `0.0.0.0` and `7860`.

The DATA4 server was verified with Python 3.11, PyTorch 2.6.0+cu124,
torchvision 0.21.0 and onnxruntime-gpu 1.23.2. Newer ONNX Runtime wheels
may require CUDA 13 and silently fall back to CPU on this server.
Do not install CPU `onnxruntime` alongside `onnxruntime-gpu`.

For a new environment, install CUDA PyTorch from the cu124 wheel index,
then `pip install -r requirements-linux-gpu.txt` and
`pip install --no-deps rtmlib==0.0.16`. The launcher adds the source tree
to `PYTHONPATH`. RTMPose loads CUDA libraries before creating ONNX sessions.

Example persistent session on DATA4 (physical GPU 1):

```bash
mkdir -p logs
tmux new-session -d -s bba-webui 'CUDA_VISIBLE_DEVICES=1 OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 bash start_webui.sh > logs/webui.log 2>&1'
```

Open `http://<server-address>:7860`. Upload a video, check and accept the court
calibration, then start analysis. Logs are in `logs/webui.log`; outputs are
in `badmintondataprocess/runs/<run_id>/`.

Deployment verification: `PYTHONPATH=badmintondataprocess/src venv/bin/python
server_video_check.py web` uploads `videos/demo.mp4`, accepts its calibration,
and checks that the WebUI returns an analysis video and downloadable results.
This creates a new run and uses the service's configured GPU.
