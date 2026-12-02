"""Isolated WFBARNet worker; invoked by file path with its own interpreter.

Uses upstream public modules without importing their generic ``src`` package
into BBA. WFBARNet is Apache-2.0: https://github.com/M-WhiteXFox/WFBARNet.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
import warnings


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument('--weights', required=True)
    parser.add_argument('--video', required=True)
    parser.add_argument('--output', required=True)
    parser.add_argument('--device', choices=['auto', 'cpu', 'cuda'], required=True)
    parser.add_argument('--threshold', type=float, required=True)
    args = parser.parse_args()
    import torch
    from badminton_data_process._vendor.wfbarnet.models.track_branch import TrackBranch
    from badminton_data_process._vendor.wfbarnet.postprocess.adaptive_track import AdaptiveTrackPostProcessor
    from badminton_data_process._vendor.wfbarnet.utils.video import iter_video_frame_windows, probe_video

    if args.device == 'cuda' and not torch.cuda.is_available():
        raise RuntimeError('WFBARNet CUDA was requested but is not available')
    # Upstream permits partially compatible checkpoints; BBA must reject them.
    with warnings.catch_warnings():
        warnings.filterwarnings('error', message='TrackNet checkpoint did not load cleanly.*')
        branch = TrackBranch(model_weight=args.weights, device=args.device, score_thr=args.threshold)
    meta = probe_video(args.video)
    if meta.fps <= 0 or meta.width <= 0 or meta.height <= 0:
        raise ValueError('WFBARNet input video has invalid dimensions or FPS')
    post = AdaptiveTrackPostProcessor(fps=meta.fps, route='candidate_graph', reliable_context=False)
    output = Path(args.output)
    count = 0
    processed = 0

    def progress() -> None:
        print(json.dumps({'processed': processed, 'total': meta.frame_count}), flush=True)

    with output.open('w', encoding='utf-8') as stream:
        def emit(decision) -> None:
            nonlocal count
            if int(decision.payload['frame_id']) != count:
                raise ValueError('WFBARNet emitted noncontiguous frame IDs')
            track = decision.track
            stream.write(json.dumps({
                'frame_id': count, 'x': float(track.ball_xy[0]),
                'y': float(track.ball_xy[1]), 'score': float(track.score),
                'visible': bool(track.visible), 'source': decision.measured_source,
            }, allow_nan=False) + '\n')
            count += 1

        batch = []

        def infer_batch() -> None:
            nonlocal processed
            candidates = branch.infer_batch_candidate_results([item[2] for item in batch])
            if len(candidates) != len(batch):
                raise ValueError('WFBARNet inference batch length mismatch')
            for (frame_id, frame, _), points in zip(batch, candidates):
                for decision in post.push(points, frame_shape=frame.shape, payload={'frame_id': frame_id}):
                    emit(decision)
                processed += 1
            progress()
            batch.clear()

        for item in iter_video_frame_windows(args.video):
            batch.append(item)
            if len(batch) == 8:
                infer_batch()
        if batch:
            infer_batch()
        for decision in post.flush():
            emit(decision)
    if count == 0 or count != processed or (meta.frame_count > 0 and count != meta.frame_count):
        raise ValueError(f'Incomplete WFBARNet decode: emitted={count}, decoded={processed}, expected={meta.frame_count}')
    progress()


if __name__ == '__main__':
    main()
