"""BBA camera/video tracking entry point without the retired desktop project."""
import argparse
from pathlib import Path


def main(argv=None):
    from badminton_data_process._vendor.wfbarnet._paths import PROJECT_ROOT
    from badminton_data_process._vendor.wfbarnet.models.track_branch import TrackBranch
    from badminton_data_process._vendor.wfbarnet.runners.tracknet_realtime_runner import TrackNetRealtimeRunner
    parser = argparse.ArgumentParser(description='Camera or streaming video shuttle tracking (experimental).')
    parser.add_argument('source', help='Camera index or video path')
    parser.add_argument('--weights', default=str(PROJECT_ROOT / 'weights/wfbarnet/model_best.pt'))
    parser.add_argument('--output-dir', type=Path, required=True)
    parser.add_argument('--device', default='auto')
    parser.add_argument('--max-frames', type=int)
    parser.add_argument('--display', action='store_true', help='Requires a graphical desktop')
    args = parser.parse_args(argv)
    branch = TrackBranch(model_weight=args.weights, device=args.device, score_thr=.35)
    runner = TrackNetRealtimeRunner(track_branch=branch, output_dir=args.output_dir,
                                    display=args.display, max_frames=args.max_frames)
    runner.run(args.source)
    return 0
