"""The launcher names an FFmpeg folder for Oída only when Oída's decoder needs one."""

from test_planner_service import config, stack


def supervisor(tmp_path, monkeypatch, binds, profile="mac-mps"):
    module = stack()
    path, _ = config(tmp_path, planner_port=None, planning=False)
    path.write_text(path.read_text() + f'[profiles]\noida = "{profile}"\n')
    kegs = [tmp_path / "ffmpeg@8", tmp_path / "ffmpeg@7"]
    for keg in kegs:
        keg.mkdir()
    monkeypatch.setattr(module, "FFMPEG_FALLBACK_LIBS", tuple(str(keg) for keg in kegs))
    asked = []

    def decoder_binds(python, checkout, library, **_):
        asked.append(library)
        return binds(library)

    monkeypatch.setattr(module, "decoder_binds", decoder_binds)
    return module.Supervisor(module.load_config(path), path), kegs, asked


def test_nothing_is_named_when_the_decoder_binds_by_itself(tmp_path, monkeypatch):
    sup, _, asked = supervisor(tmp_path, monkeypatch, lambda library: library is None)
    env = sup.environment("testing", "g" * 32, owner="oida")
    assert "OIDA_FFMPEG_LIB_DIR" not in env and "DYLD_FALLBACK_LIBRARY_PATH" not in env
    sup.environment("testing", "g" * 32, owner="oida")
    assert asked == [None], "the decoder is asked once"


def test_a_keg_is_named_when_the_decoder_needs_it(tmp_path, monkeypatch):
    sup, kegs, asked = supervisor(
        tmp_path, monkeypatch, lambda library: library == str(kegs_of(tmp_path)[1])
    )
    env = sup.environment("testing", "g" * 32, owner="oida")
    assert env["OIDA_FFMPEG_LIB_DIR"] == str(kegs[1].resolve())
    assert env["DYLD_FALLBACK_LIBRARY_PATH"].split(":")[0] == str(kegs[1])
    assert asked == [None, str(kegs[0]), str(kegs[1])]


def test_when_nothing_decodes_the_first_keg_is_named_so_oida_reports_the_reason(
    tmp_path, monkeypatch
):
    sup, kegs, _ = supervisor(tmp_path, monkeypatch, lambda library: False)
    assert sup.environment("testing", "g" * 32, owner="oida")["OIDA_FFMPEG_LIB_DIR"] == str(
        kegs[0].resolve()
    )


def test_the_stub_profile_asks_nothing(tmp_path, monkeypatch):
    sup, kegs, asked = supervisor(tmp_path, monkeypatch, lambda library: True, profile="stub")
    assert sup.environment("testing", "g" * 32, owner="oida")["OIDA_FFMPEG_LIB_DIR"] == str(
        kegs[0].resolve()
    )
    assert asked == []


def kegs_of(tmp_path):
    return [tmp_path / "ffmpeg@8", tmp_path / "ffmpeg@7"]
