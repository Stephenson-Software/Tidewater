import json
import os

import pytest

from tak.ui import UIType

from tidewater import facts
from tidewater import game as gameModule
from tidewater.game import Tidewater, describeSlot
from tidewater.state import MetaState
from conftest import ScriptedUI


@pytest.fixture
def scripted(monkeypatch):
    """Build Tidewater against a ScriptedUI instead of a real front-end."""
    holder = {}

    def fakeCreate(uiType, prompt, header, **kwargs):
        ui = ScriptedUI(holder["script"], header)
        ui.currentPrompt = prompt
        holder["ui"] = ui
        return ui

    monkeypatch.setattr(gameModule, "createUserInterface", fakeCreate)

    def make(script):
        holder["script"] = script
        game = Tidewater()
        return game, holder["ui"]

    return make


# The whole solution, from a fresh save, in two loops. Every label here is a
# menu row or a dialogue question; the ScriptedUI fails loudly if one is
# missing or unavailable, so this is the test that says the game is solvable.
LOOP_ONE = [
    "Start a new game",
    "Talk to Sam",
    "What about the bell",
    "[Back]",  # 8 -> 9: SAM_BELL
    "Go to the bank",
    "Talk to Margaret",
    "old books about the harbour bell",
    "[Back]",  # 9 -> 10: MARIGOLD
    "Go home",
    "Sleep until the bell",  # -> storm, bell, reset
]
LOOP_TWO = (
    [
        "Go home",
    ]
    + ["Wait an hour"] * 10
    + [  # 8 -> 18
        "Go to the tavern",
        "Talk to Old Tom",
        "I know about the Marigold",
        "[Back]",  # 18 -> 19: rope
        "Go to the docks",
        "Climb the tower and hang the bell rope",  # 19 -> 20
        "Wait in the tower for eleven",  # -> the bell, for real
        "Quit",
    ]
)


def test_the_loop_can_be_broken_in_two_loops(scripted):
    game, ui = scripted(LOOP_ONE + LOOP_TWO)
    game.play()

    assert game.meta.loopBroken is True
    assert game.meta.loops == 2
    assert game.meta.endings == ["bell"]
    for fact in (
        facts.SAM_BELL,
        facts.MARIGOLD,
        facts.THE_STORM,
        facts.THE_BELL,
        facts.THE_ROPE,
        facts.LOOP_BROKEN,
    ):
        assert game.meta.knows(fact), fact
    assert ui.saw("This has happened before")
    assert ui.saw(
        "[You've been through this day before"
    )  # the journal unlock, announced once
    assert ui.saw("[You know when the storm comes")  # the plan, announced once
    assert ui.saw("broken the loop")
    assert ui.cleanedUp
    # The save on disk carries the ending.
    with open(game.saveFileManager.get_save_path("save.json")) as f:
        assert json.load(f)["meta"]["loopBroken"] is True


# The other way to the Marigold's name: Gilbert's hint instead of Sam's.
LOOP_ONE_VIA_SHOP = [
    "Start a new game",
    "Go to Gilbert's shop",
    "Talk to Gilbert",
    "What's the matter with Old Tom?",
    "[Back]",  # 8 -> 9: GILBERT_LEDGERS
    "Go to the bank",
    "Talk to Margaret",
    "old books about the harbour bell",
    "[Back]",  # 9 -> 10: MARIGOLD
    "Go home",
    "Sleep until the bell",
]


def test_gilberts_hint_is_the_other_way_to_the_ledger(scripted):
    game, ui = scripted(LOOP_ONE_VIA_SHOP + LOOP_TWO)
    game.play()
    assert game.meta.loopBroken is True
    assert game.meta.knows(facts.GILBERT_LEDGERS) and not game.meta.knows(
        facts.SAM_BELL
    )


def test_the_header_follows_the_state(scripted):
    game, ui = scripted(LOOP_ONE + LOOP_TWO)
    game.play()
    chips = [[c["text"] for c in h["chips"]] for h in ui.headers]
    assert chips[1] == [
        "Loop 1",
        "8:00 AM",
        "The Docks",
        "Known: 0/%d" % len(facts.FACTS),
    ]
    assert any("Loop 2" in c and "Carrying: the bell rope" in c for c in chips)
    hung = [c for c in chips if "Loop 2" in c and "8:00 PM" in c][0]
    assert "Carrying: the bell rope" not in hung  # hung, not carried
    assert chips[-1][0] == "Day 1 after the bell"
    assert ui.headers[-1]["title"] == "Tidewater - Day 1 after the bell"


def test_the_first_loop_alone_does_not_break_anything(scripted):
    game, ui = scripted(LOOP_ONE + ["Quit"])
    game.play()
    assert game.meta.loops == 2 and not game.meta.loopBroken
    assert game.loop.hour == 8 and game.loop.location == "docks"
    assert game.meta.knows(facts.THE_STORM)  # slept through it, still heard it


def test_toms_line_needs_the_name_and_the_docks_need_the_rope(scripted):
    # Without the Marigold's name, Tom's question is not on the menu.
    game, ui = scripted(
        ["Start a new game", "Go home"]
        + ["Wait an hour"] * 10
        + ["Go to the tavern", "Talk to Old Tom", "I know about the Marigold"]
    )
    with pytest.raises(AssertionError) as error:
        game.play()
    assert "not on menu" in str(error.value)


def test_the_storm_cuts_the_docks_off(scripted):
    game, ui = scripted(
        ["Start a new game", "Go home"] + ["Wait an hour"] * 13 + ["Go to the docks"]
    )
    with pytest.raises(AssertionError) as error:
        game.play()
    assert "storm" in str(error.value)
    assert game.loop.hour == 21


def test_being_on_the_docks_when_the_storm_hits_drives_you_home(scripted):
    game, ui = scripted(["Start a new game"] + ["Wait an hour"] * 13 + ["Quit"])
    game.play()
    assert game.loop.location == "home"
    assert ui.saw("driven back up the front")


def test_fishing_is_the_same_every_loop(scripted):
    game, ui = scripted(
        [
            "Start a new game",
            "Fish",
            "Fish",
            "Go home",
            "Sleep until the bell",
            "Fish",
            "Fish",
            "Quit",
        ]
    )
    game.play()
    # The prompt line above the docks menu carries the catch.
    catches = [m[3] for m in ui.menus if m[3].startswith("An hour on the water")]
    assert len(catches) == 4
    assert catches[:2] == catches[2:]
    assert game.meta.loops == 2
    assert game.loop.rngDraws == 2


def test_a_saved_game_reloads_where_it_left_off(scripted, tmp_path):
    game, ui = scripted(LOOP_ONE + ["Quit"])
    game.play()

    game2, ui2 = scripted(
        [
            "Load Slot 1",
            "Go home",
            "Read your journal",
            "What is happening to you",
            "What you know",
            "Close the journal",
            "Quit",
        ]
    )
    game2.play()
    assert game2.meta.loops == 2
    assert game2.meta.knows(facts.MARIGOLD)
    assert ui2.menus[0][1][0] == "Load Slot 1 (Loop 2, 4 known)"
    assert ui2.saw("* The Marigold - loop 1")
    assert ui2.saw("* The bell - loop 1")
    assert ui2.saw("* marks the trail")


def test_the_journal_is_not_offered_in_the_first_loop(scripted):
    game, ui = scripted(["Start a new game", "Go home", "Quit"])
    game.play()
    homeMenu = [m for m in ui.menus if m[0].startswith("Home")][0]
    assert not any("journal" in label for label in homeMenu[1])


def test_quitting_the_save_menu_plays_nothing_but_cleans_up(scripted):
    game, ui = scripted(["Quit"])
    game.play()
    assert game.running is False and ui.cleanedUp
    assert len(ui.menus) == 1


def test_a_damaged_save_is_copied_aside_and_started_fresh(scripted, tmp_path):
    game, ui = scripted(["Start a new game", "Quit"])
    game.play()
    path = game.saveFileManager.get_save_path("save.json")
    with open(path, "w") as f:
        f.write(
            '{"version": 1, "meta": {"loops": 0, "facts": []}, "loop": {"hour": 8}}'
        )  # loops < 1

    # Damaged slots are listed but unpickable, so the way in is a new slot -
    # unless the file parses as JSON, as this one does: then it is loadable
    # and fails schema validation on the way in.
    game2, ui2 = scripted(["Load Slot 1", "Quit"])
    game2.play()
    assert game2.failedLoad
    assert ui2.saw("could not be read")
    assert any(
        name.startswith("save.json.damaged-")
        for name in os.listdir(os.path.dirname(path))
    )
    assert game2.meta.loops == 1


def test_a_damaged_save_that_cannot_be_copied_says_so(scripted, monkeypatch):
    game, ui = scripted(["Start a new game", "Quit"])
    game.play()
    path = game.saveFileManager.get_save_path("save.json")
    damagedText = (
        '{"version": 1, "meta": {"loops": 0, "facts": []}, "loop": {"hour": 8}}'
    )
    with open(path, "w") as f:
        f.write(damagedText)

    def refuse(src, dst):
        raise OSError("read-only")

    monkeypatch.setattr(gameModule.shutil, "copy2", refuse)
    game2, ui2 = scripted(["Load Slot 1", "Quit"])
    game2.play()
    assert ui2.saw("could not be read")
    assert ui2.saw("It could not be copied aside, so it was left as it is.")
    assert not ui2.saw("A copy was kept at")
    assert not any(
        name.startswith("save.json.damaged-")
        for name in os.listdir(os.path.dirname(path))
    )
    assert game2.meta.loops == 1
    # The only copy of the damaged run is still there: play went to slot 2.
    with open(path) as f:
        assert f.read() == damagedText
    assert game2.saveFileManager.selected_save_slot == 2
    assert os.path.exists(game2.saveFileManager.get_save_path("save.json"))


def test_with_no_free_slot_a_damaged_save_is_not_overwritten(scripted, monkeypatch):
    def refuse(source, destination):
        raise OSError("read-only")

    game, ui = scripted(["Start a new game", "Quit"])
    game.play()
    path = game.saveFileManager.get_save_path("save.json")
    with open(path, "w") as f:
        f.write('{"version": 1}')
    monkeypatch.setattr(gameModule.shutil, "copy2", refuse)
    monkeypatch.setattr(
        gameModule.SaveFileManager, "get_next_available_slot", lambda self: None
    )
    game2, ui2 = scripted(["Load Slot 1", "Quit"])
    game2.play()
    assert ui2.saw("it will not be saved")
    with open(path) as f:
        assert f.read() == '{"version": 1}'
    assert os.listdir(os.path.dirname(path)) == ["save.json"]


def test_a_save_that_fails_halfway_leaves_the_old_one(scripted, monkeypatch):
    def fullDisk(data, saveFile, **options):
        saveFile.write("{")
        raise OSError("no space left")

    game, ui = scripted(["Start a new game", "Quit"])
    game.play()
    path = game.saveFileManager.get_save_path("save.json")
    with open(path) as f:
        before = f.read()
    monkeypatch.setattr(gameModule.json, "dump", fullDisk)
    with pytest.raises(OSError):
        game.save()
    with open(path) as f:
        assert f.read() == before
    assert os.listdir(os.path.dirname(path)) == ["save.json"]


def test_a_save_in_an_unknown_place_wakes_on_the_docks(scripted):
    game, ui = scripted(["Start a new game", "Quit"])
    game.play()
    path = game.saveFileManager.get_save_path("save.json")
    with open(path, encoding="utf-8") as saveFile:
        data = json.load(saveFile)
    data["loop"]["location"] = "the old mill"  # a string the schema allows
    with open(path, "w", encoding="utf-8") as saveFile:
        json.dump(data, saveFile)

    game2, ui2 = scripted(["Load Slot 1", "Quit"])
    game2.play()
    assert game2.failedLoad is None
    assert game2.loop.location == "docks"
    assert ui2.menus[1][0].startswith("You wake on the docks")
    with open(path, encoding="utf-8") as saveFile:
        assert json.load(saveFile)["loop"]["location"] == "docks"


def test_loading_a_later_loop_catches_up_its_unlocks_silently(scripted):
    game, ui = scripted(["Start a new game", "Quit"])
    game.play()
    path = game.saveFileManager.get_save_path("save.json")
    # A save from before the unlocks were recorded: the rope is known and the
    # loop has turned, but nothing has been granted.
    with open(path, "w") as f:
        json.dump(
            {
                "version": 1,
                "meta": {"loops": 3, "facts": [facts.THE_ROPE], "unlocked": []},
                "loop": {"hour": 8},
            },
            f,
        )

    game2, ui2 = scripted(["Load Slot 1", "Quit"])
    game2.play()
    assert game2.meta.unlocked == ["journal", "resolve"]
    assert not any(text.startswith("[") for text in ui2.dialogues)
    assert not game2.showOpening
    assert ui2.menus[-1][3] == "The docks again. What would you like to do?"


def test_slotMetadata_reads_the_save_menu_summary():
    data = {
        "meta": {
            "loops": 4,
            "facts": ["the_bell", "the_storm", "a_retired_fact"],
            "loopBroken": True,
        }
    }
    assert gameModule.slotMetadata("slot", data) == {
        "loops": 4,
        "known": 2,
        "loopBroken": True,
    }
    # The same count the header shows once the save is loaded.
    assert len(MetaState.fromDict(data["meta"]).facts) == 2
    assert gameModule.slotMetadata("slot", {}) == {
        "loops": 1,
        "known": 0,
        "loopBroken": False,
    }


def test_describeSlot():
    assert describeSlot({"loops": 3, "known": 2}) == "Loop 3, 2 known"
    assert (
        describeSlot({"loops": 3, "known": 7, "loopBroken": True})
        == "loop broken, 7 known"
    )
