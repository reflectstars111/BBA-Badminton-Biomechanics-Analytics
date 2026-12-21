from badminton_data_process.mobile.identity import CLIPS, identify


def test_verified_source_and_overlapping_edits(tmp_path):
    report = {
        "analysis_id": "test",
        "revision": 3,
        "scope": "dual_side",
        "timeline": {
            "status": "verified",
            "source_fps": 30,
            "segments": [
                {"rally_id": "001", "source_start_frame": 0, "source_end_frame": 140}
            ],
        },
    }
    video = tmp_path / "v1_027.mp4"
    video.write_bytes(b"not the expected file")
    assert not identify(report, {"file_name": video.name}, video).identity_confirmed
    results = []
    for key, clip in CLIPS.items():
        info = {"known_clip": key, "frame_count": clip["end"] - clip["start"]}
        result = identify(report, info, video)
        assert result.identity_confirmed and not result.scoring_allowed
        assert result.rallies[0].raw_start_frame == clip["start"]
        assert result.rallies[0].near in result.players
        assert all(c.near_before != c.near_after for c in result.changes)
        assert not identify(
            report, {**info, "frame_count": 90}, video
        ).identity_confirmed
        results.append(result)
    assert len({r.source_id for r in results}) == 4
    assert (
        results[0].match_id == results[1].match_id
        and results[0].source_id == results[1].source_id
    )
    report["timeline"]["status"] = "unavailable"
    assert not identify(report, info, video).identity_confirmed
