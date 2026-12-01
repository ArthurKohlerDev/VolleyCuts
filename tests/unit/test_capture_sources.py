import pytest

from volleycuts.capture.sources import SyntheticSource, TwitchSource


def test_twitch_source_only_builds_validated_channel():
    source = TwitchSource("123", "456", "channel_1")
    assert source.streamlink_arguments("720p60") == (
        "--stdout",
        "https://www.twitch.tv/channel_1",
        "720p60",
    )
    with pytest.raises(ValueError):
        source.streamlink_arguments("best --unsafe")


@pytest.mark.parametrize("login", ["https://evil.invalid/foo", "../private", "Channel", "--help"])
def test_twitch_source_rejects_noncanonical_login(login):
    with pytest.raises(ValueError):
        TwitchSource("123", "456", login)


def test_synthetic_source_disallows_filter_injection():
    assert "testsrc2=size=640x360:rate=30" in SyntheticSource(640, 360, 30).ffmpeg_inputs()
    with pytest.raises(ValueError):
        SyntheticSource(641, 360, 30)
