from pathlib import Path
import sys

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from OWNd.profiles import (
    CANONICAL_PROFILE_ORDER,
    DEFAULT_SUPPORTED_WHO,
    WHO_ALARM,
    WHO_AUTOMATION,
    WHO_AUXILIARY,
    WHO_CEN,
    WHO_CEN_PLUS,
    WHO_DOOR_ENTRY,
    WHO_ENERGY,
    WHO_HEATING,
    WHO_LIGHTING,
    WHO_LOAD_CONTROL,
    WHO_LOCK,
    WHO_SCENARIO,
    WHO_SOUND,
    WHO_SOUND_DIFFUSION,
    _PROFILES,
    Bticino3488Profile,
    F450Profile,
    F452Profile,
    F452VProfile,
    F453Profile,
    F453AVProfile,
    F454Profile,
    F455Profile,
    F459Profile,
    F460Profile,
    F461Profile,
    GatewayProfile,
    GenericGatewayProfile,
    H4684Profile,
    H4890Profile,
    L4686SDKProfile,
    MH200NProfile,
    MH200Profile,
    MH201Profile,
    MH202Profile,
    MyHomeServer1Profile,
    canonical_profiles,
    get_gateway_profile,
    parse_firmware_version,
)


@pytest.mark.parametrize("name", ["MH200", "mh200", "MH-200", "MH 200"])
def test_mh200_is_not_the_mh200n(name: str) -> None:
    """A live MH200 answers *#16*0*5## with every amplifier and source (#53)."""
    profile = get_gateway_profile(name)

    assert isinstance(profile, MH200Profile)
    assert profile.model_name == "MH200"
    assert profile.supports_audio is True
    assert profile.supports_who(WHO_SOUND)


def test_mh200_keeps_the_mh200n_pacing() -> None:
    mh200 = get_gateway_profile("MH200")
    mh200n = get_gateway_profile("MH200N")

    assert isinstance(mh200n, MH200NProfile)
    assert mh200.max_command_sessions == mh200n.max_command_sessions == 1
    assert mh200.command_queue_delay == mh200n.command_queue_delay
    assert mh200.max_queue_size == mh200n.max_queue_size
    assert mh200.event_keepalive_interval == mh200n.event_keepalive_interval
    # Legrand WHO 25 spec (2010, p. 13): MH200 lacks WHO 25 (CEN+ / dry contact & IR); MH200N supports it.
    # Firmware 2.1.2 on MH200 ships bt_difson (WHO 16) without bt_multi (WHO 22); MH200N 1.1.8 ships both.
    # WHO 18: a physical MH200N 1.1.8 answers *#18*51*51## and the 010108 image translates it
    # (energy-ts10.tsv:24,27, ack/out); the MH200 020102 image NACKs all 50 WHO 18 frames with no bus output.
    assert set(mh200n.supported_who) - set(mh200.supported_who) == {
        WHO_CEN_PLUS,
        WHO_SOUND_DIFFUSION,
        WHO_ENERGY,
    }
    assert mh200.supports_who(WHO_CEN) is True
    assert not mh200.supports_who(WHO_CEN_PLUS)
    assert not mh200.supports_who(WHO_SOUND_DIFFUSION)
    assert mh200.supports_who(WHO_DOOR_ENTRY) is True
    assert mh200.supports_who(WHO_LOCK) is True
    assert mh200n.supports_who(WHO_CEN) is True
    assert mh200n.supports_who(WHO_CEN_PLUS) is True
    assert mh200n.supports_who(WHO_SOUND_DIFFUSION) is True
    assert mh200n.supports_who(WHO_DOOR_ENTRY) is True
    assert mh200n.supports_who(WHO_LOCK) is True


def test_door_entry_matches_firmware_bt_vct_routing() -> None:
    """Door entry WHO 6 / WHO 8 matches binary bt_vct routing across all families."""
    assert WHO_DOOR_ENTRY not in DEFAULT_SUPPORTED_WHO
    assert WHO_LOCK not in DEFAULT_SUPPORTED_WHO
    # Gateways with no bt_vct / no door-entry support:
    for model in ("F450", "F452", "F455", "F460", "F461", "MH201", "MyHomeServer1"):
        profile = get_gateway_profile(model)
        assert not profile.supports_who(WHO_DOOR_ENTRY), model
        assert not profile.supports_who(WHO_LOCK), model
    # Gen 2 bt_vct (<chi>8</chi>) without HlsNeeded=8: bidirectional WHO 8 only, no WHO 6
    for model in ("F454", "F459"):
        profile = get_gateway_profile(model)
        assert not profile.supports_who(WHO_DOOR_ENTRY), model
        assert profile.supports_who(WHO_LOCK), model
        assert WHO_LOCK not in profile.rx_only_who, model
    # 3488 (Gen 2c bt_vct + cfg/openserver HlsNeeded=8): no WHO 6, WHO 8 RX-only on TCP:20000
    p3488_vct = get_gateway_profile("3488")
    assert not p3488_vct.supports_who(WHO_DOOR_ENTRY)
    assert p3488_vct.supports_who(WHO_LOCK)
    assert p3488_vct.rx_only_who == (WHO_LOCK,)
    # Gen 1 bt_vct (<chi>6.7</chi>): WHO 6 TX+RX, WHO 8 RX-only
    for model in ("H4684", "MH200", "F453", "F453AV", "MH200N", "MH202"):
        profile = get_gateway_profile(model)
        assert profile.supports_who(WHO_DOOR_ENTRY), model
        assert profile.supports_who(WHO_LOCK), model
        assert WHO_LOCK in profile.rx_only_who, model
    # Bare-metal L4686SDK: WHO 6 only, no WHO 8
    sdk = get_gateway_profile("L4686SDK")
    assert sdk.supports_who(WHO_DOOR_ENTRY) is True
    assert sdk.supports_who(WHO_LOCK) is False


def test_mh200n_audio_enabled_and_verified() -> None:
    """MH200N verified answering *#16*0*5## without NACK (MyHOME#427 comment 5848181845)."""
    profile = get_gateway_profile("MH200N")

    assert profile.supports_audio is True
    assert profile.supports_who(WHO_SOUND)


def test_profile_lookup_accepts_common_name_variants() -> None:
    profile = get_gateway_profile("MyHome Server 1")

    assert profile.model_name == "MyHomeServer1"
    assert profile.supports_session_count(4)
    # Firmware oracle: every WHO 16 frame is refused; sound is WHO 22.
    assert not profile.supports_who(WHO_SOUND)
    assert profile.supports_who(WHO_SOUND_DIFFUSION)
    # Firmware oracle proves MyHomeServer1 omits bt_energia and rejects WHO 3
    assert not profile.supports_who(WHO_LOAD_CONTROL)


def test_myhomeserver1_lacks_who3_load_control() -> None:
    """MyHomeServer1 and F461 firmwares do not package bt_energia and reject WHO 3."""
    for model in ("MyHomeServer1", "F461"):
        profile = get_gateway_profile(model)
        assert WHO_LOAD_CONTROL not in profile.supported_who
        assert not profile.supports_who(WHO_LOAD_CONTROL)
    for model in ("MH200", "MH200N", "F454", "MH202"):
        profile = get_gateway_profile(model)
        assert profile.supports_who(WHO_LOAD_CONTROL)


def test_f461_profile_lookup() -> None:
    profile = get_gateway_profile("F461")

    assert profile.model_name == "F461"
    assert profile.supports_session_count(4)
    assert profile.supports_hmac is True
    assert profile.command_queue_delay == 0.05
    assert profile.supports_native_transitions is True
    assert not profile.supports_who(WHO_LOAD_CONTROL)


def test_f455_basic_gateway_has_no_audio() -> None:
    """F455 Basic Gateway has a single SCS bus and no audio hardware (RA00125AB / MyHOME#466)."""
    f455 = get_gateway_profile("F455")
    assert f455.supports_audio is False
    assert not f455.supports_who(WHO_SOUND)
    assert not f455.supports_who(WHO_SOUND_DIFFUSION)
    assert f455.event_keepalive_interval is None
    assert f455.max_command_sessions == 4
    assert f455.default_command_sessions == 2


def test_unknown_gateway_uses_conservative_limits() -> None:
    profile = get_gateway_profile("Future gateway")

    assert profile.model_name == "Future gateway"
    assert profile.max_command_sessions == 1
    assert profile.event_keepalive_interval is None


def test_v2_profile_compatibility_aliases() -> None:
    profile = get_gateway_profile("MH201")

    assert profile.max_workers == profile.max_command_sessions
    assert profile.default_workers == profile.default_command_sessions
    assert profile.command_delay == profile.command_queue_delay
    assert profile.can_support_workers(1)


def test_load_control_and_sound_diffusion_have_distinct_who_codes() -> None:
    assert WHO_LOAD_CONTROL == 3
    assert WHO_SOUND_DIFFUSION == 22
    assert WHO_LOAD_CONTROL in DEFAULT_SUPPORTED_WHO
    assert WHO_SOUND_DIFFUSION in DEFAULT_SUPPORTED_WHO


@pytest.mark.parametrize("name", ["H4890", "h4890", "AM4890", "LN4890", "LN4890A", "4890"])
def test_4890_family_carries_the_burglar_alarm(name: str) -> None:
    """The H4890 relays the alarm bus: WHO 5 frames are in the MyHOME#466 and #564 captures."""
    profile = get_gateway_profile(name)

    assert isinstance(profile, H4890Profile)
    assert profile.model_name == "H4890"
    assert profile.supports_who(WHO_ALARM)
    # Class default plus WHO 5: absence in a trace is not inferred.
    assert set(profile.supported_who) == {*DEFAULT_SUPPORTED_WHO, WHO_ALARM}
    assert "Burglar alarm (WHO 5)" in profile.features_summary


def test_h4890_does_not_claim_a_measured_auth_scheme() -> None:
    summary = get_gateway_profile("H4890").features_summary
    assert "Auth unmeasured" in summary
    assert "HMAC" not in summary and "Legacy password" not in summary


@pytest.mark.parametrize("name", ["HC4890", "MH4892", "MH4893C", "3487", "myhometouch", "myhometouch10"])
def test_other_touch_screens_stay_generic_until_captured(name: str) -> None:
    """Only the 3.5" 4890 family is measured; other screens may carry WHO 4 and must not be restricted."""
    profile = get_gateway_profile(name)

    assert not isinstance(profile, H4890Profile)


@pytest.mark.parametrize("name", ["MH202", "mh202", "MH-202", "MH 202"])
def test_mh202_carries_the_burglar_alarm(name: str) -> None:
    """The MH202 relays the alarm bus: WHO 5 frames verified in MyHOME#564 (comment 5917195080)."""
    profile = get_gateway_profile(name)

    assert isinstance(profile, MH202Profile)
    assert profile.model_name == "MH202"
    assert profile.supports_who(WHO_ALARM)
    assert set(DEFAULT_SUPPORTED_WHO) <= set(profile.supported_who)
    assert "Burglar alarm (WHO 5)" in profile.features_summary


def test_only_supported_families_advertise_the_alarm() -> None:
    """Only profiles with bt_alarm / coso / cosoai (or H4890 capture) claim WHO 5."""
    assert WHO_ALARM == 5
    assert WHO_ALARM not in DEFAULT_SUPPORTED_WHO
    expected_alarm = {
        "f453",
        "f453av",
        "f454",
        "f459",
        "h4684",
        "h4890",
        "mh200",
        "mh200n",
        "mh202",
    }
    for key, profile in _PROFILES.items():
        assert profile.supports_who(WHO_ALARM) is (key in expected_alarm), key


def test_only_mh20x_families_advertise_who17_scenario() -> None:
    """Only MH200, MH200N, MH201, and MH202 ship a WHO 17 scenario scheduler."""
    assert WHO_SCENARIO == 17
    assert WHO_SCENARIO not in DEFAULT_SUPPORTED_WHO
    expected_who17 = {"mh200", "mh200n", "mh201", "mh202"}
    for key, profile in _PROFILES.items():
        assert profile.supports_who(WHO_SCENARIO) is (key in expected_who17), key


def test_canonical_order_covers_registry() -> None:
    assert set(CANONICAL_PROFILE_ORDER) == set(_PROFILES)


def test_sound_system_feature_matches_capabilities() -> None:
    """Sound is labelled iff a profile supports WHO 16 or audio, and measured only when audio_measured."""
    for profile in _PROFILES.values():
        has_sound = profile.supports_who(WHO_SOUND) or profile.supports_audio
        summary = profile.features_summary
        assert ("Sound system (WHO 16)" in summary) is (
            has_sound and profile.audio_measured
        )
        assert ("Sound unmeasured" in summary) is (
            has_sound and not profile.audio_measured
        )


def test_sound_is_measured_only_where_a_reply_is_captured() -> None:
    """Gateways shipping bt_difson (or L4686SDK/H4890 WHO 16) advertise Sound system (WHO 16)."""
    measured = {
        key
        for key, profile in _PROFILES.items()
        if "Sound system (WHO 16)" in profile.features_summary
    }
    assert measured == {
        "f453",
        "f453av",
        "f454",
        "f459",
        "h4684",
        "h4890",
        "l4686sdk",
        "mh200",
        "mh200n",
        "mh202",
    }
    for key in (
        "3488",
        "f452",
        "f452v",
        "f460",
        "f461",
        "myhomeserver1",
    ):
        profile = _PROFILES[key]
        assert profile.supports_audio is True
        assert profile.audio_measured is False
        assert "Sound unmeasured" in profile.features_summary
    for key in ("f450", "f455", "mh201"):
        profile = _PROFILES[key]
        assert profile.supports_audio is False
        assert not profile.supports_who(WHO_SOUND)
        assert not profile.supports_who(WHO_SOUND_DIFFUSION)
        assert "Sound system (WHO 16)" not in profile.features_summary
        assert "Sound unmeasured" not in profile.features_summary
    assert get_gateway_profile("F453AV", "2.1.7").audio_measured is True


def test_hmac_profiles_never_show_legacy_auth() -> None:
    """Profiles with HMAC authentication never advertise legacy password auth."""
    for profile in canonical_profiles():
        if profile.supports_hmac:
            assert "Legacy password auth" not in profile.features_summary


def test_slow_hmac_profile_does_not_pick_up_sound_or_legacy_auth_from_delay() -> None:
    """A 150 ms delay profile does not inherit sound or legacy auth heuristics."""
    custom = GatewayProfile(
        model_name="SlowHMAC",
        command_queue_delay=0.15,
        supports_hmac=True,
        supports_audio=False,
        supported_who=(WHO_LIGHTING,),
    )
    assert custom.features_summary == "Safe pacing, HMAC-SHA2"
    assert "Legacy password auth" not in custom.features_summary
    assert "Sound system (WHO 16)" not in custom.features_summary


def test_mh201_shows_clock_diagnostics() -> None:
    """MH201 includes Clock diagnostics from extra_features."""
    mh201 = get_gateway_profile("MH201")
    assert "Clock diagnostics" in mh201.features_summary


def test_gateway_profile_summary_properties() -> None:
    """Verify summary strings across diverse gateway families."""
    mhs1 = get_gateway_profile("MyHomeServer1")
    assert mhs1.concurrency_summary == "4 sessions (2 default)"
    assert mhs1.queue_delay_summary == "20 ms"
    assert mhs1.keepalive_summary == "OS TCP only"
    assert (
        mhs1.features_summary
        == "HMAC-SHA2, Native transitions, Extended frames, Sound unmeasured"
    )

    f454 = get_gateway_profile("F454")
    assert f454.concurrency_summary == "4 sessions"
    assert f454.queue_delay_summary == "50 ms"
    assert f454.keepalive_summary == "90 s"
    assert (
        f454.features_summary
        == "HMAC-SHA2, Native transitions, Extended frames, Sound system (WHO 16), Burglar alarm (WHO 5)"
    )

    f455 = get_gateway_profile("F455")
    assert f455.concurrency_summary == "4 sessions (2 default)"
    assert f455.queue_delay_summary == "50 ms"
    assert f455.keepalive_summary == "OS TCP only"
    assert (
        f455.features_summary
        == "HMAC-SHA1, Native transitions, Extended frames"
    )

    mh200 = get_gateway_profile("MH200")
    assert mh200.concurrency_summary == "1 session"
    assert mh200.queue_delay_summary == "150 ms"
    assert mh200.keepalive_summary == "90 s"
    assert (
        mh200.features_summary
        == "Safe pacing, Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5)"
    )

    mh200n = get_gateway_profile("MH200N")
    assert mh200n.concurrency_summary == "1 session"
    assert mh200n.queue_delay_summary == "150 ms"
    assert mh200n.keepalive_summary == "90 s"
    assert (
        mh200n.features_summary
        == "Safe pacing, Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5)"
    )

    generic = get_gateway_profile("Unknown")
    assert generic.keepalive_summary == "OS TCP only"
    assert generic.features_summary == "Conservative fallback"


def test_readme_gateway_profiles_table_is_in_sync() -> None:
    """Verify README.md gateway profiles table matches OWNd.profiles declarations."""
    from scripts.update_readme_profiles import sync_readme_profiles

    assert sync_readme_profiles(check_only=True) is True, (
        "README.md gateway profiles table is out of date. "
        "Run 'python scripts/update_readme_profiles.py' to update it."
    )


def test_parse_firmware_version_normalization_and_edges() -> None:
    """Verify parse_firmware_version normalizes inputs and prevents comparison flaws."""
    # None and empty
    assert parse_firmware_version(None) == (0, 0, 0)
    assert parse_firmware_version("") == (0, 0, 0)
    assert parse_firmware_version([]) == (0, 0, 0)
    assert parse_firmware_version(()) == (0, 0, 0)

    # Standard dotted strings
    assert parse_firmware_version("2.1.7") == (2, 1, 7)
    assert parse_firmware_version("1.0.19") == (1, 0, 19)
    assert parse_firmware_version("3.0.0") == (3, 0, 0)

    # Shorter strings / tuples zero-padded to at least 3 parts (V, R, B)
    assert parse_firmware_version("2.1") == (2, 1, 0)
    assert parse_firmware_version("2") == (2, 0, 0)
    assert parse_firmware_version((2, 1)) == (2, 1, 0)
    assert parse_firmware_version([2, 1]) == (2, 1, 0)
    assert parse_firmware_version((2,)) == (2, 0, 0)

    # Integer inputs
    assert parse_firmware_version(2) == (2, 0, 0)

    # Lists / tuples of strings
    assert parse_firmware_version(["2", "1", "7"]) == (2, 1, 7)
    assert parse_firmware_version(("2", "1")) == (2, 1, 0)
    assert parse_firmware_version(["v2", "1"]) == (2, 1, 0)
    assert parse_firmware_version([2, None, 1]) == (2, 1, 0)

    # Longer tuples preserved
    assert parse_firmware_version("2.1.7.4") == (2, 1, 7, 4)
    assert parse_firmware_version((2, 1, 7, 4)) == (2, 1, 7, 4)

    # Prefixed strings
    assert parse_firmware_version("v1.0.19") == (1, 0, 19)
    assert parse_firmware_version("FW 2.1.7") == (2, 1, 7)

    # Non-digit string or unparseable fallback
    assert parse_firmware_version("unknown") == (0, 0, 0)
    assert parse_firmware_version(3.14) == (0, 0, 0)

    # Crucial tuple comparison bug prevention:
    assert parse_firmware_version((2, 1)) >= (2, 1, 0)
    assert parse_firmware_version("2.1") >= (2, 1, 0)
    assert parse_firmware_version("2.1") < (2, 1, 7)


def test_f452_and_f452v_profiles() -> None:
    """F452/F452V drop only WHO 25, the one subsystem Legrand documents (as NO)."""
    for model, cls in (("F452", F452Profile), ("F452V", F452VProfile)):
        profile = get_gateway_profile(model)
        assert isinstance(profile, cls)
        assert profile.model_name == model
        assert profile.max_command_sessions == 1
        # Nothing is measured: pacing copied from the MH200, auth unmeasured.
        assert profile.command_queue_delay == MH200Profile().command_queue_delay
        assert profile.auth_measured is False
        assert "Auth unmeasured" in profile.features_summary
        assert "Legacy password auth" not in profile.features_summary
        # WHO_25.pdf p. 13 / WHO_15-25.pdf p. 24: F452 and F452V NO.
        assert not profile.supports_who(WHO_CEN_PLUS)
        assert profile.supports_who(WHO_CEN)
        # Everything else is the undocumented class default, not an exclusion.
        dropped = set(DEFAULT_SUPPORTED_WHO) - set(profile.supported_who)
        assert dropped == {WHO_CEN_PLUS}
        assert profile.supports_audio is GatewayProfile("X").supports_audio


def test_f453_profile() -> None:
    """F453 adds WHO 5 (bt_alarm) and WHO 6/8 (Gen 1b bt_vct) on top of DEFAULT_SUPPORTED_WHO."""
    f453 = get_gateway_profile("F453")
    assert isinstance(f453, F453Profile)
    assert f453.model_name == "F453"
    assert f453.max_command_sessions == 1
    assert f453.command_queue_delay == MH200Profile().command_queue_delay
    assert set(f453.supported_who) == {
        *DEFAULT_SUPPORTED_WHO,
        WHO_ALARM,
        WHO_DOOR_ENTRY,
        WHO_LOCK,
    }
    assert f453.supports_who(WHO_CEN_PLUS)
    assert f453.supports_who(WHO_ENERGY)
    assert not f453.supports_who(WHO_SCENARIO)
    assert f453.rx_only_who == (WHO_LOCK,)
    # Verified by firmware oracle (F453 010100 openserver + bt_difson):
    assert f453.supports_hmac is False
    assert f453.auth_measured is True
    assert f453.audio_measured is True
    assert "Legacy password auth" in f453.features_summary
    assert "Sound system (WHO 16)" in f453.features_summary


def test_f453av_profile_firmware_discrimination() -> None:
    """F453AV adds WHO 25 from firmware 2.1.7, the first version Legrand lists as YES."""
    note = "CEN+ documented from FW 2.1.7"

    # 1. Unknown firmware: conservative, without CEN+.
    f453av_default = get_gateway_profile("F453AV")
    assert isinstance(f453av_default, F453AVProfile)
    assert f453av_default.firmware_version is None
    assert f453av_default.supports_who(WHO_CEN) is True
    assert f453av_default.supports_who(WHO_CEN_PLUS) is False
    assert set(DEFAULT_SUPPORTED_WHO) - set(f453av_default.supported_who) == {
        WHO_CEN_PLUS
    }
    assert note in f453av_default.extra_features
    assert note in f453av_default.features_summary
    assert f453av_default.auth_measured is True
    assert f453av_default.audio_measured is True
    assert f453av_default.supports_hmac is False
    assert f453av_default.command_queue_delay == MH200Profile().command_queue_delay

    # 2. 1.0.19 is documented NO; versions between 1.0.19 and 2.1.7 are not
    # documented and are treated conservatively as without CEN+.
    for old_fw in ["1.0.19", "2.1.0", (2, 1), [1, 0, 19]]:
        profile = get_gateway_profile("F453AV", firmware_version=old_fw)
        assert isinstance(profile, F453AVProfile)
        assert profile.supports_who(WHO_CEN_PLUS) is False
        assert note in profile.extra_features

    # 3. 2.1.7 is documented YES; later versions keep it.
    for new_fw in ["2.1.7", "3.0.14", (2, 1, 7), [2, 1, 7]]:
        profile = get_gateway_profile("F453AV", firmware_version=new_fw)
        assert isinstance(profile, F453AVProfile)
        assert set(profile.supported_who) == {
            *DEFAULT_SUPPORTED_WHO,
            WHO_ALARM,
            WHO_DOOR_ENTRY,
            WHO_LOCK,
        }
        assert note not in profile.extra_features

    # Direct F453AVProfile construction with tuple/list
    profile_list = F453AVProfile(firmware_version=[2, 1, 7])
    assert profile_list.firmware_version == "2.1.7"
    assert profile_list.supports_who(WHO_CEN_PLUS) is True

    # Empty inputs resolve to None firmware_version and conservative profile
    for empty_fw in ["", [], (), None]:
        empty_prof = F453AVProfile(firmware_version=empty_fw)
        assert empty_prof.firmware_version is None
        assert empty_prof.supports_who(WHO_CEN_PLUS) is False
        assert note in empty_prof.extra_features


def test_firmware_version_is_keyword_only() -> None:
    """Adding firmware_version must not shift positional profile construction."""
    profile = GatewayProfile("X", 4)
    assert profile.max_command_sessions == 4
    assert profile.firmware_version is None
    assert GatewayProfile("X", firmware_version="1.0").firmware_version == "1.0"


def test_catalog_aliases_resolution() -> None:
    """Item numbers resolve to the gateway that shares their MHCatalogue.db item."""
    # 573992 (Arteor F453AV): WHO_25.pdf p. 13
    f453av_cat = get_gateway_profile("573992")
    assert isinstance(f453av_cat, F453AVProfile)
    assert not f453av_cat.supports_who(WHO_CEN_PLUS)

    f453av_cat_fw = get_gateway_profile("573992", "2.1.7")
    assert isinstance(f453av_cat_fw, F453AVProfile)
    assert f453av_cat_fw.supports_who(WHO_CEN_PLUS) is True

    # Named Arteor variants
    assert isinstance(get_gateway_profile("Arteor 573992", "2.1.7"), F453AVProfile)
    assert isinstance(get_gateway_profile("Arteor F453AV"), F453AVProfile)

    # 003598 / 03598 (F454): MyHOME_Suite Version History
    assert isinstance(get_gateway_profile("003598"), F454Profile)
    assert isinstance(get_gateway_profile("03598"), F454Profile)
    assert isinstance(get_gateway_profile("0 035 98"), F454Profile)

    # 003594 / 03594 (F455): MyHOME_Suite Version History
    assert isinstance(get_gateway_profile("003594"), F455Profile)
    assert isinstance(get_gateway_profile("03594"), F455Profile)
    assert isinstance(get_gateway_profile("0 035 94"), F455Profile)

    # 03565 / 003565 (MH200N): WHO_25.pdf p. 13, MyHOME_Suite Version History
    assert isinstance(get_gateway_profile("03565"), MH200NProfile)
    assert isinstance(get_gateway_profile("003565"), MH200NProfile)

    # 003535 / 03535 (MH202): MHCatalogue.db EN_DEVICE id_item 1902 only;
    # no public page shows the pair.
    assert isinstance(get_gateway_profile("003535"), MH202Profile)
    assert isinstance(get_gateway_profile("03535"), MH202Profile)


def test_owngateway_reactive_profile_upgrade_on_firmware() -> None:
    """OWNGateway dynamically upgrades profile when firmware is updated or supplied at discovery."""
    from OWNd.connection import OWNGateway

    # Initialize without firmware: conservative F453AV
    gw = OWNGateway({"address": "192.168.1.50", "modelName": "F453AV"})
    assert gw.firmware is None
    assert gw.profile.supports_who(WHO_CEN_PLUS) is False
    assert "CEN+ documented from FW 2.1.7" in gw.profile.features_summary

    # Reactive update when firmware is learned
    gw.firmware = "2.1.7"
    assert gw.firmware == "2.1.7"
    assert gw.profile.supports_who(WHO_CEN_PLUS) is True
    assert "CEN+ documented from FW 2.1.7" not in gw.profile.features_summary

    # Downgrade / older firmware
    gw.firmware = "1.0.19"
    assert gw.profile.supports_who(WHO_CEN_PLUS) is False

    # Empty string resets firmware to None and conservative profile
    gw.firmware = ""
    assert gw.firmware is None
    assert gw.profile.supports_who(WHO_CEN_PLUS) is False

    # Initialize with firmware in discovery_info
    gw_with_fw = OWNGateway({
        "address": "192.168.1.50",
        "modelName": "F453AV",
        "modelNumber": "2.1.7",
    })
    assert gw_with_fw.firmware == "2.1.7"
    assert gw_with_fw.profile.supports_who(WHO_CEN_PLUS) is True

    # Initialize with empty string in discovery_info
    gw_empty_fw = OWNGateway({
        "address": "192.168.1.50",
        "modelName": "F453AV",
        "modelNumber": "",
    })
    assert gw_empty_fw.firmware is None
    assert gw_empty_fw.profile.supports_who(WHO_CEN_PLUS) is False


def test_owngateway_event_properties() -> None:
    """OWNGatewayEvent exposes public firmware_version and device_type properties."""
    from OWNd.message.gateway import OWNGatewayEvent

    evt_fw = OWNGatewayEvent("*#13**16*2*1*7##")
    assert evt_fw.firmware_version == "2.1.7"
    assert evt_fw.device_type is None

    evt_dev = OWNGatewayEvent("*#13**15*200##")
    assert (
        evt_dev.device_type
        == "F454 / F455 / MyHomeServer1 / MH202 / F461 / H4890 / F450 / F459 / F460 / MH201 / 3488"
    )
    assert evt_dev.device_type_code == "200"
    assert evt_dev.firmware_version is None

    from OWNd.message.gateway import OWNGatewayDiagnosticEvent

    f453_diag = OWNGatewayDiagnosticEvent("*#1013**1*16*0*1*0##")
    assert f453_diag.device_type == "F453"


def test_profile_no_auth_features() -> None:
    """A profile with neither HMAC nor password auth reports neither in features_summary."""
    profile = GatewayProfile(
        model_name="OpenGateway",
        supports_hmac=False,
        requires_password=False,
        supports_audio=False,
    )
    assert "Legacy password auth" not in profile.features_summary
    assert "HMAC-SHA2" not in profile.features_summary


@pytest.mark.parametrize(
    "name",
    [
        "H4684",
        "h4684",
        "H/L4684",
        "HL4684",
        "HC4684",
        "L4684",
        "N4684",
        "NT4684",
        "LGRH4684",
        "LGR4684",
    ],
)
def test_h4684_profile(name: str) -> None:
    """H4684 colour touch screen, UPnP H/L4684 spelling, and brand variants resolve to H4684Profile."""
    profile = get_gateway_profile(name)
    assert isinstance(profile, H4684Profile)
    assert profile.model_name == "H4684"
    assert profile.auth_measured is True
    assert profile.audio_measured is True
    assert (
        profile.features_summary
        == "Legacy password auth, Sound system (WHO 16), Burglar alarm (WHO 5)"
    )
    assert profile.supports_who(WHO_LIGHTING) is True
    assert profile.supports_who(WHO_AUTOMATION) is True
    assert profile.supports_who(WHO_LOAD_CONTROL) is True
    assert profile.supports_who(WHO_HEATING) is True
    assert profile.supports_who(WHO_ALARM) is True
    assert profile.supports_who(WHO_DOOR_ENTRY) is True
    assert profile.supports_who(WHO_LOCK) is True
    assert profile.supports_who(WHO_AUXILIARY) is True
    assert profile.supports_who(WHO_CEN) is True
    assert profile.supports_who(WHO_SOUND) is True
    assert not profile.supports_who(WHO_ENERGY)
    assert profile.supports_energy_instant_power is False
    assert not profile.supports_who(WHO_SCENARIO)
    assert not profile.supports_who(WHO_SOUND_DIFFUSION)
    assert not profile.supports_who(WHO_CEN_PLUS)


def test_h4684_profile_firmware_gated_who22() -> None:
    """Physical H/L4684 firmware 6.x ships bt_multi (WHO 22), while 2.x omits it."""
    fw2 = get_gateway_profile("H/L4684", "2.0.54")
    assert isinstance(fw2, H4684Profile)
    assert fw2.firmware_version == "2.0.54"
    assert not fw2.supports_who(WHO_SOUND_DIFFUSION)

    fw6 = get_gateway_profile("H/L4684", "6.0.11")
    assert isinstance(fw6, H4684Profile)
    assert fw6.firmware_version == "6.0.11"
    assert fw6.supports_who(WHO_SOUND) is True
    assert fw6.supports_who(WHO_SOUND_DIFFUSION) is True
    assert not fw6.supports_who(WHO_SCENARIO)
    assert not fw6.supports_who(WHO_CEN_PLUS)

    fw6_tuple = H4684Profile(firmware_version=(6, 0, 0))
    assert fw6_tuple.firmware_version == "6.0.0"
    assert fw6_tuple.supports_who(WHO_SOUND_DIFFUSION) is True


def _central_capabilities(profile: GatewayProfile) -> tuple[str | bool | None, ...]:
    """WHO 4 generation, season commands, #0#C addressing and QUIRK-10 offset."""
    return (
        profile.thermo_generation,
        profile.supports_central_season_commands,
        profile.supports_four_zone_central,
        profile.has_four_zone_c1_program_offset_quirk,
    )


# own-firmware-oracle findings/bt-termo.md, thermo-central-mode and
# thermo-four-zone-central.
GEN_A = ("A", False, False, False)
GEN_B = ("B", True, True, False)
GEN_C = ("C", True, True, False)
GEN_C_COSO = ("C-coso", True, True, True)
GEN_D = ("D", True, True, True)
BARE_METAL = ("bare-metal", True, True, None)
BARE_METAL_C1_REPLAYED = ("bare-metal", True, True, False)
UNMEASURED = (None, None, None, None)


@pytest.mark.parametrize(
    ("model", "code", "expected"),
    [
        ("H4684", "020054", GEN_A),
        ("MH200", "020102", GEN_A),
        ("F453", "010100", GEN_B),
        ("F453AV", "030014", GEN_B),
        ("MH200N", "010108", GEN_B),
        ("F450", "020010", GEN_C),
        ("F454", "020051", GEN_C),
        ("F459", "020105", GEN_C),
        ("MH202", "010024", GEN_C_COSO),
        ("F460", "020012", GEN_D),
        ("F461", "020011", GEN_D),
        ("MyHomeServer1", "028206", GEN_D),
        ("3488", "030205", GEN_D),
        ("F455", "010102", BARE_METAL),
        ("MH201", "030644", BARE_METAL),
        ("L4686SDK", "012001", BARE_METAL_C1_REPLAYED),
    ],
)
def test_thermo_generation_of_emulated_builds_and_model_defaults(
    model: str, code: str, expected: tuple[str | bool | None, ...]
) -> None:
    """The catalogued image and a model without a known firmware agree."""
    parts = tuple(int(code[i : i + 2]) for i in (0, 2, 4))
    dotted = ".".join(map(str, parts))
    for version in (None, code, dotted, parts, list(parts)):
        profile = get_gateway_profile(model, version)
        assert profile.firmware_version == (dotted if version else None)
        assert _central_capabilities(profile) == expected


@pytest.mark.parametrize(
    ("model", "firmware", "expected"),
    [
        # Reported by physical gateways (MyHOME tests/fixtures).
        ("MHS1", "2.87.13", GEN_D),
        ("MHS1", "3.87.13", GEN_D),
        ("MH200", "2.1.0", GEN_A),
        ("MH202", "1.0.21", GEN_C_COSO),
        ("F453", "2.0.10", GEN_B),
        ("F455", "1.0.76", BARE_METAL),
        ("F455", "1.0.86", BARE_METAL),
        ("MH201", "3.3.6", BARE_METAL),
        ("MH201", "3.6.27", BARE_METAL),
        ("MH201", "3.6.43", BARE_METAL),
        # Listed by Legrand for WHO 25 only (WHO_25.pdf p. 13).
        ("F453AV", "1.0.19", GEN_B),
        ("573992", "2.1.7", GEN_B),
        # Neither emulated nor captured.
        ("F461", "2.0.12", GEN_D),
        ("F461", "9.9.9", GEN_D),
        ("L4686SDK", "9.9.9", BARE_METAL_C1_REPLAYED),
    ],
)
def test_other_firmware_keeps_the_generation_of_its_model(
    model: str, firmware: str, expected: tuple[str | bool | None, ...]
) -> None:
    """Learning the firmware must not drop what the model is known to do."""
    default = get_gateway_profile(model)
    profile = get_gateway_profile(model, firmware)
    assert type(profile) is type(default)
    assert profile.firmware_version == firmware
    assert _central_capabilities(profile) == _central_capabilities(default) == expected
    assert profile.supports_heating_actuator_status is default.supports_heating_actuator_status
    assert get_gateway_profile(model) == default


@pytest.mark.parametrize("model", CANONICAL_PROFILE_ORDER)
def test_unparseable_firmware_counts_as_unknown(model: str) -> None:
    """MyHOME recorded the firmware of a physical HL4684 as "Unknown" (MyHOME#466)."""
    default = get_gateway_profile(model)
    profile = get_gateway_profile(model, "Unknown")
    assert profile.firmware_version == "Unknown"
    assert _central_capabilities(profile) == _central_capabilities(default)
    assert profile.supported_who == default.supported_who


@pytest.mark.parametrize(
    "firmware",
    [None, "", "Unknown", "020054", "2.0.50", "2.0.54", "2.1.0", (2, 0, 54), "5.99.99"],
)
def test_h4684_below_firmware_6_is_gen_a(
    firmware: str | tuple[int, ...] | None,
) -> None:
    profile = get_gateway_profile("H/L4684", firmware)
    assert _central_capabilities(profile) == GEN_A
    assert not profile.supports_who(WHO_SOUND_DIFFUSION)


@pytest.mark.parametrize(
    "firmware", ["6.0.0", "060000", "6.0.11", (6, 0, 11), [6, 0, 11], "7.0.0"]
)
def test_h4684_from_firmware_6_is_unmeasured(
    firmware: str | tuple[int, ...] | list[int],
) -> None:
    """The 6.0.11 captures rule out Gen A and hold no central unit frame."""
    profile = get_gateway_profile("H/L4684", firmware)
    assert _central_capabilities(profile) == UNMEASURED
    assert profile.supports_who(WHO_SOUND_DIFFUSION)


@pytest.mark.parametrize(
    ("firmware", "expected"),
    [
        ("1.0.34", GEN_B),
        ("010034", GEN_B),
        ((1, 0, 34), GEN_B),
        ("2.0", GEN_C),
        ("2.0.50", GEN_C),
        ("2.0.51", GEN_C),
    ],
)
def test_f454_firmware_1_is_gen_b(
    firmware: str | tuple[int, ...], expected: tuple[str | bool | None, ...]
) -> None:
    """1.0.34 refuses plain-zone writes that 2.0.51 forwards (MyHOME#697, #994)."""
    assert _central_capabilities(get_gateway_profile("F454", firmware)) == expected


@pytest.mark.parametrize("model", ["F452", "F452V", "H4890", "3578", "Generic", None])
def test_unmeasured_central_capabilities(model: str | None) -> None:
    for firmware in (None, "4.0.15"):
        assert _central_capabilities(get_gateway_profile(model, firmware)) == UNMEASURED


def test_owngateway_keeps_central_capabilities_once_firmware_is_known() -> None:
    """A WHO 13 firmware reply changes them only where the model has a proven break."""
    from OWNd.connection import OWNGateway

    mhs1 = OWNGateway({"address": "192.168.1.50", "modelName": "MyHomeServer1"})
    assert _central_capabilities(mhs1.profile) == GEN_D
    mhs1.firmware = "3.87.13"
    assert _central_capabilities(mhs1.profile) == GEN_D

    h4684 = OWNGateway({"address": "192.168.1.50", "modelName": "H/L4684"})
    assert _central_capabilities(h4684.profile) == GEN_A
    h4684.firmware = "6.0.11"
    assert _central_capabilities(h4684.profile) == UNMEASURED


def test_profile_injection_capability_flags() -> None:
    """Verify injection capability flags against live F461 and binary backtraces."""
    # Gen D bt_termo (#0 write supported) + bt_supervisione (WHO 18 reply-form
    # parsed as READ request with payload discarded -> False):
    for model in ("F461", "F460"):
        p = get_gateway_profile(model)
        assert p.supports_dimension_response_injection is False
        assert p.supports_who4_command_injection is True
        assert p.supports_who18_response_injection is False

    for model in ("MyHomeServer1", "3488"):
        p = get_gateway_profile(model)
        assert p.supports_dimension_response_injection is None
        assert p.supports_who4_command_injection is True
        assert p.supports_who18_response_injection is False

    # Non-Gen-D Linux gateways: WHO 18 reply-form and WHO 4 #0 write both proven False
    # (bt-termo.md §1/§3.5 & oracle audit-pending.tsv:38 *#4*50*#0*0215## -> nack/silent):
    for model in ("F450", "F453", "F453AV", "F454", "F459", "MH200", "MH200N", "MH202", "H4684"):
        p = get_gateway_profile(model)
        assert p.supports_dimension_response_injection is None
        assert p.supports_who4_command_injection is False
        assert p.supports_who18_response_injection is False

    # Bare-metal gateways: WHO 4 #0 write proven absent -> False
    for model in ("F455", "MH201", "L4686SDK"):
        p = get_gateway_profile(model)
        assert p.supports_who4_command_injection is False

    # Unmeasured / generic models stay None
    for model in ("F452", "F452V", "H4890", "unknown-model"):
        p = get_gateway_profile(model)
        assert p.supports_dimension_response_injection is None
        assert p.supports_who4_command_injection is None
        assert p.supports_who18_response_injection is None


@pytest.mark.parametrize("model", ["F461", "MyHomeServer1", "MHS1", "MyHome Server 1"])
def test_who16_is_not_advertised_where_the_oracle_refuses_it(model: str) -> None:
    """Every WHO 16 frame of the oracle (86 per gateway, sound-who16-source and
    others) is ``nack``/``silent`` on F461 020011 and MyHomeServer1 028206: no
    translator forwards it; a live F461 2.0.11 NACKs ``*#16*0*5##`` within
    5 ms and a MyHomeServer1 NACKs it in the MyHOME issue_466 trace fixture
    (MyHOME#459). They forward WHO 22 (``sound-who22``), so sound stays
    advertised through WHO 22 and ``supports_audio``.
    """
    profile = get_gateway_profile(model)

    assert not profile.supports_who(WHO_SOUND)
    assert profile.supports_who(WHO_SOUND_DIFFUSION)
    assert profile.supports_audio is True


@pytest.mark.parametrize(
    "model", ["F454", "MH200N", "MH200", "H4684", "F453", "F453AV", "H4890", "MH202"]
)
def test_who16_stays_on_gateways_that_forward_it(model: str) -> None:
    """MH202: the oracle refuses WHO 16 commands, but a live MH202 relays WHO 16
    state frames from an F441M (``*#16*41*1*1##``, MyHOME#669), so it keeps
    owning WHO 16 events."""
    assert get_gateway_profile(model).supports_who(WHO_SOUND)


@pytest.mark.parametrize(
    (
        "model",
        "general_status",
        "zone_status",
        "actuator_status",
        "humidity_request",
        "interface_requests",
    ),
    [
        # Oracle + live multi-session captures (MyHOME#629, #799, #866)
        ("3488", False, True, True, True, False),
        ("067259", False, True, True, True, False),
        ("F454", False, True, True, False, False),
        ("003598", False, True, True, False, False),
        ("F461", False, True, True, True, False),
        ("MyHomeServer1", False, True, True, True, False),
        ("MHS1", False, True, True, True, False),
        ("MH202", False, True, False, False, False),
        ("03535", False, True, False, False, False),
        ("003535", False, True, False, False, False),
        # Gen B gateways: *#4*0## polls non-existent zone 0 point-to-point
        # (thermo-four-zone-central.tsv:41, findings/bt-termo.md QUIRK-15) and
        # stalls with 0 replies on physical plants (zone_status left None).
        ("F453", False, None, False, False, False),
        ("F453AV", False, None, False, False, False),
        ("MH200N", False, None, False, False, False),
        ("F450", False, None, True, False, False),
        ("F459", False, None, True, True, False),
        ("F460", False, True, True, True, False),
        # Live F455 1.0.76 + bare-metal 1.1.2 disassembly (0x08025c30):
        # *#4*0##, *#4*Z*60##, and #4#II are all False; zone/actuator status
        # remain None for caller policy.
        ("F455", False, None, None, False, False),
        ("003594", False, None, None, False, False),
        # Single-session / scenario gateways in oracle (zone_status left None for caller policy)
        ("H4684", False, None, False, False, False),
        ("H/L4684", False, None, False, False, False),
        ("MH200", False, None, False, False, False),
        # Live MH201 sweep (#466) + bare-metal 3.6.44 disassembly: no *#4*0##,
        # no DIM 60 humidity, no #4#II interface routing.
        ("MH201", False, None, None, False, False),
        ("L4686SDK", None, None, None, False, False),
        # Unmeasured in WHO 4 oracle / captures
        ("F452", None, None, None, None, None),
        ("F452V", None, None, None, None, None),
        ("H4890", None, None, None, None, None),
        ("UnknownModel", None, None, None, None, None),
    ],
)
def test_who4_heating_capability_flags(
    model: str,
    general_status: bool | None,
    zone_status: bool | None,
    actuator_status: bool | None,
    humidity_request: bool | None,
    interface_requests: bool | None,
) -> None:
    """Verify declarative WHO 4 request capability flags across gateway profiles."""
    profile = get_gateway_profile(model)
    assert profile.supports_general_heating_status is general_status
    assert profile.supports_heating_zone_status is zone_status
    assert profile.supports_heating_actuator_status is actuator_status
    assert profile.supports_heating_humidity_request is humidity_request
    assert profile.supports_interface_zone_requests is interface_requests


def test_mh200n_carries_energy_management() -> None:
    """A physical MH200N 1.1.8 answers *#18*51*51## in 0.19 s (MyHOME issue_466 sweep,
    317 WHO 18 frames in four captures) and the 010108 image translates *#18*51*113## and
    *#18*51*51## (energy-ts10.tsv:24,27, ack/out). The MH200 020102 image NACKs them with no bus output."""
    assert get_gateway_profile("MH200N").supports_who(WHO_ENERGY)
    assert get_gateway_profile("003565").supports_who(WHO_ENERGY)
    assert get_gateway_profile("03565").supports_who(WHO_ENERGY)
    assert not get_gateway_profile("MH200").supports_who(WHO_ENERGY)


@pytest.mark.parametrize(
    ("name", "expected"),
    [("MH200N", True), ("003565", True), ("03565", True), ("MH200", False)],
)
def test_mh200n_reports_instant_power(name: str, expected: bool) -> None:
    """275 of the 317 WHO 18 frames of the four MH200N captures are DIMENSION 113 (active power),
    and the 010108 image translates *#18*51*113## (energy-ts10.tsv:24, ack/out). The MH200 keeps
    its own flags."""
    profile = get_gateway_profile(name)
    assert profile.supports_who(WHO_ENERGY) is expected
    assert profile.supports_energy_instant_power is expected


def test_new_backtrace_profiles_and_aliases() -> None:
    """Verify F450, F459, F460, L4686SDK profiles, F455/MH201/3488 fixes, and aliases."""
    f450 = get_gateway_profile("F450")
    assert isinstance(f450, F450Profile)
    assert f450.supported_who == (WHO_HEATING,)
    assert f450.supports_audio is False
    assert f450.supports_energy_instant_power is False
    assert f450.supports_hmac is False

    f459 = get_gateway_profile("F459")
    assert isinstance(f459, F459Profile)
    assert f459.supports_hmac is True
    assert f459.audio_measured is True
    assert f459.supports_native_transitions is True
    assert f459.supports_extended_frames is True
    assert f459.supports_who(WHO_ALARM) is True
    assert f459.supports_who(WHO_LOCK) is True
    assert f459.supports_who(WHO_SOUND) is True
    assert f459.supports_who(WHO_SOUND_DIFFUSION) is True
    assert f459.supports_who(WHO_DOOR_ENTRY) is False
    assert f459.supports_who(WHO_SCENARIO) is False

    f460 = get_gateway_profile("F460")
    assert isinstance(f460, F460Profile)
    assert f460.forces_hmac is True
    assert f460.remote_blocked_who == (0, 1, 2, 4, 9, 14, 15, 18, 22, 29)
    assert f460.supports_who(WHO_LOAD_CONTROL) is False
    assert f460.supports_who(WHO_SOUND) is False
    assert f460.supports_who(WHO_SCENARIO) is False
    assert f460.supports_who(WHO_SOUND_DIFFUSION) is True
    assert "Remote BlockWho on fw 2.0.12" in f460.features_summary

    f455 = get_gateway_profile("F455")
    assert isinstance(f455, F455Profile)
    assert f455.hmac_algorithm == "HMAC-SHA1"
    assert not f455.supports_who(WHO_LOAD_CONTROL)
    assert not f455.supports_who(WHO_CEN)
    assert not f455.supports_who(WHO_SCENARIO)
    assert f455.supports_who(WHO_AUXILIARY) is True
    assert f455.emits_cover_pre_move_stop is True

    mh201 = get_gateway_profile("MH201")
    assert isinstance(mh201, MH201Profile)
    assert mh201.supports_audio is False
    assert mh201.supports_native_transitions is True
    assert mh201.emits_cover_pre_move_stop is False
    assert mh201.rx_only_who == (WHO_CEN,)
    assert not mh201.supports_who(WHO_LOAD_CONTROL)
    assert not mh201.supports_who(WHO_SOUND)
    assert not mh201.supports_who(WHO_SOUND_DIFFUSION)
    assert mh201.supports_who(WHO_SCENARIO) is True

    mh202 = get_gateway_profile("MH202")
    assert isinstance(mh202, MH202Profile)
    assert mh202.supports_native_transitions is True
    assert mh202.audio_measured is True
    assert mh202.emits_cover_pre_move_stop is False
    assert mh202.supports_who(WHO_SCENARIO) is True

    p3488 = get_gateway_profile("3488")
    assert isinstance(p3488, Bticino3488Profile)
    assert p3488.supports_native_transitions is True
    assert p3488.supports_extended_frames is True
    assert p3488.forces_hmac is True
    assert p3488.emits_cover_pre_move_stop is True
    assert p3488.supports_who(WHO_LOCK) is True
    assert p3488.rx_only_who == (WHO_LOCK,)
    assert p3488.supports_who(WHO_AUXILIARY) is True

    l4686 = get_gateway_profile("L4686SDK")
    assert isinstance(l4686, L4686SDKProfile)
    assert l4686.default_port == 0
    assert l4686.requires_password is False
    assert l4686.supports_audio is True
    assert l4686.audio_measured is True
    assert l4686.emits_cover_pre_move_stop is False
    assert l4686.supports_who4_command_injection is False
    assert l4686.supports_who(WHO_LIGHTING) is True
    assert l4686.supports_who(WHO_HEATING) is True
    assert l4686.supports_who(WHO_SOUND) is True
    assert not l4686.supports_who(WHO_SOUND_DIFFUSION)
    assert "Serial" in l4686.features_summary or "USB" in l4686.features_summary

    h4684 = get_gateway_profile("H4684")
    assert isinstance(h4684, H4684Profile)
    assert h4684.rx_only_who == (WHO_LOCK, WHO_AUXILIARY)
    assert h4684.supports_who4_command_injection is False

    for non_gen_d in ("F450", "F453", "F453AV", "F454", "F459", "MH200", "MH200N", "MH202", "H4684"):
        assert get_gateway_profile(non_gen_d).supports_who4_command_injection is False, non_gen_d

    for alias, expected_cls in (
        ("067292", H4890Profile),
        ("67292", H4890Profile),
        ("573958", H4890Profile),
        ("078479", H4890Profile),
        ("78479", H4890Profile),
        ("HW4890", H4890Profile),
        ("HOMETOUCH", Bticino3488Profile),
        ("SMARTDES", Bticino3488Profile),
        ("LGRF452", F452Profile),
        ("LGRMH200", MH200Profile),
        ("H4684_IP", H4684Profile),
        ("4686SDK", L4686SDKProfile),
        ("L4686USB", L4686SDKProfile),
        ("N4686SDK", L4686SDKProfile),
        ("NT4686SDK", L4686SDKProfile),
        ("3559", L4686SDKProfile),
        ("03559", L4686SDKProfile),
        ("003559", L4686SDKProfile),
        ("088230", L4686SDKProfile),
        ("0 882 30", L4686SDKProfile),
        ("003597", F450Profile),
        ("03597", F450Profile),
        ("0 035 97", F450Profile),
    ):
        assert isinstance(get_gateway_profile(alias), expected_cls), alias


def test_supports_who_tx_and_rx_semantics() -> None:
    """Verify directional TX/RX and remote BlockWho helpers across affected profiles."""
    # F460: local (127.0.0.1) allows shipped WHOs; remote TCP blocks remote_blocked_who on both TX & RX.
    f460 = get_gateway_profile("F460")
    assert f460.supports_who(WHO_LIGHTING) is True
    assert f460.supports_who_tx(WHO_LIGHTING) is True
    assert f460.supports_who_rx(WHO_LIGHTING) is True
    assert f460.supports_who_tx(WHO_LIGHTING, remote=True) is False
    assert f460.supports_who_rx(WHO_LIGHTING, remote=True) is False
    assert f460.supports_who_tx(WHO_CEN_PLUS, remote=True) is True
    assert f460.supports_who_rx(WHO_CEN_PLUS, remote=True) is True
    assert f460.supports_who_tx(WHO_SOUND, remote=False) is False
    assert f460.supports_who_rx(WHO_SOUND, remote=False) is False

    # 3488: WHO 8 is RX-only (HlsNeeded=8 rejects *8*...## TX); WHO 1 is TX+RX.
    p3488 = get_gateway_profile("3488")
    assert p3488.supports_who(WHO_LOCK) is True
    assert p3488.supports_who_rx(WHO_LOCK) is True
    assert p3488.supports_who_rx(WHO_LOCK, remote=True) is True
    assert p3488.supports_who_tx(WHO_LOCK) is False
    assert p3488.supports_who_tx(WHO_LOCK, remote=True) is False
    assert p3488.supports_who_tx(WHO_LIGHTING, remote=True) is True

    # MH201: WHO 15 is RX-only (bare-metal only receives CEN).
    mh201 = get_gateway_profile("MH201")
    assert mh201.supports_who_rx(WHO_CEN) is True
    assert mh201.supports_who_tx(WHO_CEN) is False
    assert mh201.supports_who_tx(WHO_LIGHTING) is True

    # H4684: WHO 8 and WHO 9 are both RX-only.
    h4684 = get_gateway_profile("H4684")
    assert h4684.supports_who_rx(WHO_LOCK) is True
    assert h4684.supports_who_tx(WHO_LOCK) is False
    assert h4684.supports_who_rx(WHO_AUXILIARY) is True
    assert h4684.supports_who_tx(WHO_AUXILIARY) is False

    # F454 and F459: WHO 8 is both RX and TX (only gateways without HlsNeeded=8 blocking *8*).
    for model in ("F454", "F459"):
        prof = get_gateway_profile(model)
        assert prof.supports_who_rx(WHO_LOCK) is True
        assert prof.supports_who_tx(WHO_LOCK) is True


def test_serial_baudrate_keepalive_hmac_and_who22_features_summary() -> None:
    """Verify serial baudrate/keepalive, HMAC algorithm defaulting, and WHO-22 summary label."""
    l4686 = get_gateway_profile("L4686SDK")
    assert l4686.default_port == 0
    assert l4686.default_baudrate == 115200
    assert l4686.keepalive_summary == "N/A (serial)"
    assert l4686.hmac_algorithm is None

    f461 = get_gateway_profile("F461")
    assert f461.default_port == 20000
    assert f461.default_baudrate is None
    assert f461.hmac_algorithm == "HMAC-SHA2"

    f455 = get_gateway_profile("F455")
    assert f455.hmac_algorithm == "HMAC-SHA1"

    f454 = get_gateway_profile("F454")
    assert f454.supports_hmac is True
    assert f454.hmac_algorithm == "HMAC-SHA2"

    f453 = get_gateway_profile("F453")
    assert f453.supports_hmac is False
    assert f453.hmac_algorithm is None

    # A measured WHO-22-only profile must say "Sound diffusion (WHO 22)", never "(WHO 16)".
    who22_only = GatewayProfile(
        model_name="TestWHO22Only",
        supported_who=(WHO_LIGHTING, WHO_SOUND_DIFFUSION),
        supports_audio=True,
        audio_measured=True,
    )
    assert "Sound diffusion (WHO 22)" in who22_only.features_summary
    assert "Sound system (WHO 16)" not in who22_only.features_summary
    assert who22_only.hmac_algorithm is None

    # F461 / MHS1 / F460 / 3488 are WHO-22-only (no WHO 16), audio_measured=False
    assert "Sound system (WHO 16)" not in f461.features_summary


@pytest.mark.parametrize(
    "non_model",
    [
        "06:72:92",
        "67.292",
        "06:72:59",
        "67.259",
        "34.88",
        "34:88",
        "00:35:98",
        "00.35.98",
        "00:35:94",
        "03.565",
        "35:59",
        "48.90",
        "f4:54",
        "f4.61",
        "::f461",
        "[fe80::67292]",
        "192.168.34.88",
        # Hyphen / slash / underscore / non-SKU space delimited numeric strings
        "06-72-92",
        "00-35-98",
        "00-35-97",
        "34-88",
        "35-59",
        "35/59",
        "35_59",
        "35 59",
        "06 72 92",
        "08 82 30",
        # Non-ASCII Unicode digits (Arabic-Indic 3488)
        "\u0663\u0664\u0668\u0668",
    ],
)
def test_colon_and_dot_delimited_fragments_stay_generic(non_model: str) -> None:
    """MAC/IP/date/version/delimited numeric fragments must never collapse into aliases."""
    profile = get_gateway_profile(non_model)
    assert isinstance(profile, GenericGatewayProfile), f"{non_model!r} resolved to {type(profile).__name__}"
    assert profile.model_name == non_model
