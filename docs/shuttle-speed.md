# Outgoing shuttle speed

The WebUI estimates one outgoing speed per eligible shot and renders the result
for two seconds after the last frame used by the fit. It never overlays a
future fit on the contact frame. Numeric results are explicitly experimental,
not validated radar-equivalent measurements.

## Tracking

Production WebUI profiles use the official TrackNetV3 checkpoint, downloaded
from the link in https://github.com/qaz812345/TrackNetV3 (MIT).

- Path: `weights/tracknet/ckpts/TrackNet_best.pt` (relative to repository root).
- SHA256: `df867641a02712b021f04548ff4b1208ddfdb47f629ab2094ceb978667e83b1a`.
- Checkpoint parameters: sequence length 8, background concatenation.
- The inpainting checkpoint is downloaded but is not used for speed evidence.

`third_party/monotrack` and `third_party/FreeTrack` are research references.
Their code is not imported by the estimator. MonoTrack's research licence
is retained in its cloned repository.

## Geometry and physics

OpenCV estimates a metric camera from regulation court corners, assuming square
pixels, centred principal point and negligible lens distortion. Focal length is
estimated from metric homography constraints rather than a hard-coded FOV.
Optional normalized left/right net-post top coordinates add two non-coplanar
points at 1.55 m. Nonphysical camera poses and ill-conditioned fits are refused.
The 3D y axis points away from the near baseline and z points upward; the
legacy 2D court y coordinate is reflected at this boundary.

Each flight uses actual observed ball coordinates between successive shot
candidates. Candidate contacts require ball reversal and player proximity.
They are not independently verified contacts. The fitted model is
`dx/dt = v; dv/dt = (0,0,-9.81) - k*|v|*v`, with SI units and k in inverse
metres. SciPy integrates this equation and fits position, initial velocity and
drag to image observations. Player ground position is a weak prior only.

Missing/interpolated coordinates never enter the fit. Short, discontinuous,
high-error, boundary-limited, unobservable and timing-sensitive flights produce
null speed and an explicit rejection reason. Multi-start and half-frame timing
sensitivity ranges are diagnostic ranges, not statistical confidence intervals.
The displayed km/h is rounded; CSV/JSON retain one decimal.

Artifacts: `outputs/shuttle_speed/shot_speeds.csv` and `shot_speeds.json` under
each run. The manifest records the configuration and artifacts within the
demo-rendering stage. Reports include estimated shots and rejected-shot counts.

## Validation boundary

Tests recover known metric geometry and initial speed from an independent
synthetic ODE trajectory. This validates implementation, not real-video
accuracy. Real accuracy requires synchronized radar or high-speed reference
measurements; 30 fps, blur, contact timing, camera calibration and drag-model
mismatch can substantially affect initial speed. Do not relabel estimates as
measured real speeds without that evaluation.

## Deployment validation, 2026-10-16

- Entire repository test suite: 189 tests passed in the DATA4 GPU environment.
- `speed_20261016_v2`: demo.mp4, 426 frames, 414 observed shuttle detections,
  all 10 pipeline stages succeeded. All 24 shot candidates were refused.
- `webui_20261016_024653`: demo1.mp4, full upload/calibration/analysis/download
  round trip succeeded. All 34 shot candidates were refused.
- The synthetic recovery tests pass, but these real samples do not establish
  a usable or accurate outgoing-speed measurement. Reprojection error and
  initial-state ambiguity remain unresolved. No real-speed accuracy is claimed.

Next research steps are independently reviewed contact-frame/ball annotations,
measured net-post calibration, and radar or synchronized high-speed reference
speeds. These distinguish tracking/contact/calibration errors from model bias.
