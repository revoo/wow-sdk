"""Companion block: real Lua writer to Python reader, unknown values, offers and buttons."""

from __future__ import annotations

import pytest

from tests.test_statebridge import _lua_image, guid_hash, lua  # noqa: F401
from wow_sdk.companion import SPELLS, CompanionReader
from wow_sdk.statebridge import COMPANION, COUNTER, N_CELLS, STRIP_H, bar_rect, cell_rect, decode, read, read_words

WORLD = """
    PX, PY, INST, MAPPED = 9900.5, 960.25, 1, nil
    COMBAT, LOCK = false, false
    local exists, guid, name, level = UnitExists, UnitGUID, UnitName, UnitLevel
    function UnitExists(u)
      if u == "party1" then return PARTNER ~= false end
      if u == "party1target" then return PARTNER ~= false end
      if u:match("^party") then return false end
      return exists(u)
    end
    function UnitGUID(u)
      if u == "party1" then return "Player-1-PARTNER" end
      if u == "party1target" or u == "npc" or u == "questnpc" then return "Creature-0-1-2-3-2079-00000A" end
      return guid(u)
    end
    function UnitName(u)
      if u == "party1" then return "Testmate" end
      if u == "party1target" then return "Ilthalaine" end
      if u == "player" then return "Fernwhisper" end
      return name(u)
    end
    function UnitLevel(u) return ({ party1 = 7, party1target = 5 })[u] or level(u) end
    function UnitClass(u) if u == "player" then return "Druid", "DRUID", 11 end return "Hunter", "HUNTER", 3 end
    function UnitRace() return "Night Elf", "NightElf", 4 end
    function UnitPosition(u)
      if u == "party1" then return PX, PY, 0, INST end
      return S.x, S.y, 0, 1
    end
    function UnitIsConnected() return true end
    function UnitIsVisible() return true end
    function UnitInRange() return true, true end
    function UnitAffectingCombat() return COMBAT end
    function InCombatLockdown() return LOCK end
    function UnitIsUnit(a, b)
      if (a == "npc" or a == "questnpc") and b == "party1target" then return true end
      if a == "nameplate1target" and b == "party1" then return true end
      return a == b or (a == "nameplate3" and b == "player")
    end
    function IsInInstance() return false, "none" end
    function IsIndoors() return false end
    function UnitOnTaxi() return false end
    function GetGameTime() return 21, 15 end
    function GetZoneText() return "Teldrassil" end
    function GetSubZoneText() return "Shadowglen" end
    C_CVar = { GetCVarBool = function() return true end }
    C_Map.GetPlayerMapPosition = function() return MAPPED end
    C_Map.GetWorldPosFromMapPos = function(_, v) return 1, { x = 10000 - v.x * 100, y = 900 + v.y * 100 } end
    AURAS = { player = {}, party1 = { { name = "Mark of the Wild" }, { name = "Rejuvenation" } } }
    DEBUFFS = { party1 = { { name = "Venom", dispelName = "Poison" } }, player = {} }
    C_UnitAuras = { GetAuraDataByIndex = function(u, i, f) return (f == "HELPFUL" and AURAS or DEBUFFS)[u][i] end }
    KNOWN = { Wrath = 5176, Moonfire = 8921, ["Healing Touch"] = 5185, Rejuvenation = 774 }
    C_Spell = {
      GetSpellInfo = function(q)
        if type(q) == "number" then
          for n, id in pairs(KNOWN) do if id == q then return { name = n, spellID = id } end end
          return nil
        end
        return KNOWN[q] and { name = q, spellID = KNOWN[q] } or nil
      end,
      IsSpellUsable = function(n) if n == "Moonfire" then return false, true end return true, false end,
      GetSpellCooldown = function(n) return { isActive = n == "Wrath", isOnGCD = true } end,
      IsSpellInRange = function(n, u) if u == "party1" then return true end return n == "Moonfire" end,
      GetSpellPowerCost = function(n) return { { type = 0, cost = 20 + #n } } end,
    }
    BAGS = { 159, 1179, 4540, 17034 }
    C_Container.GetContainerNumSlots = function(bag) return bag == 0 and 4 or 0 end
    C_Container.GetContainerItemID = function(_, slot) return BAGS[slot] end
    C_Container.GetContainerItemInfo = function(_, slot) return { stackCount = slot * 2 } end
    C_Item = {
      GetItemSpell = function(id) return ({ [159] = "Drink", [1179] = "Drink", [4540] = "Food" })[id] end,
      GetItemInfo = function(id) return "x", "l", 1, 1, id == 1179 and 5 or 1 end,
    }
    NS.setDrink = function(id) DRINK = id end
    T = 1000
"""


def _sample(runtime):
    image, origin = _lua_image(runtime)
    state = read(image, origin)
    assert state is not None
    return state


def test_world_partner_spells_and_supplies(lua):  # noqa: F811
    lua.execute(WORLD + "frame()")
    state = _sample(lua)
    c = state.companion
    assert c is not None
    assert (c.name, c.class_id, c.race_id, c.zone, c.subzone) == ("Fernwhisper", 11, 4, "Teldrassil", "Shadowglen")
    assert (c.instance, c.indoors, c.on_taxi, c.hour, c.popup, c.auto_loot) == ("none", False, False, 21, "none", True)
    assert (c.drinks, c.foods, c.seeds, lua.globals().DRINK) == (6, 6, 8, 1179)
    p = c.partner
    assert p is not None
    assert p.pos == (9900.5, 960.25) and p.pos_source == "unit"
    assert (p.name, p.level, p.class_id, p.race_id) == ("Testmate", 7, 3, 4)
    assert (p.connected, p.visible, p.in_range) == (True, True, True)
    assert (p.target_name, p.target_npc_id, p.target_level) == ("Ilthalaine", 2079, 5)
    assert p.auras is not None and p.auras.mark and p.auras.rejuvenation and p.auras.poisoned
    assert not p.auras.thorns and c.auras is not None and not c.auras.mark
    wrath, moonfire = c.spell("Wrath"), c.spell("Moonfire")
    assert wrath.known and wrath.cd_state == "gcd" and wrath.target_in_range is False and wrath.cost == 25
    assert moonfire.lacking_mana and not moonfire.ready and moonfire.target_in_range is True
    assert c.spell("Healing Touch").ready and c.spell("Healing Touch").partner_in_range is True
    assert c.spell("Rebirth").known is False and c.spell("Fireball").known is None
    assert state.plates[0].targets_partner is True and state.plates[1].targets_partner is False


def test_spells_for_later_levels_are_not_known(lua):  # noqa: F811
    lua.execute(WORLD + """
        KNOWN.Rebirth = 20484
        C_SpellBook = { IsSpellKnown = function(id) return id ~= 20484 and id ~= 5176 end }
        local usable = C_Spell.IsSpellUsable
        C_Spell.IsSpellUsable = function(n) if n == "Rebirth" then return false, false end return usable(n) end
        frame()
    """)
    c = _sample(lua).companion
    # Wrath is usable, so one contrary answer about its rank does not hide it.
    assert c.spell("Rebirth").known is False and c.spell("Wrath").known is True


def test_unknowns_stay_unknown(lua):  # noqa: F811
    lua.execute(WORLD + "COMBAT = true; PX = nil; frame()")
    c = _sample(lua).companion
    assert c.auras is None and c.partner.auras is None and c.partner.pos is None
    # The zone map is a fallback, and another continent is never a position.
    lua.execute("MAPPED = { x = 0.5, y = 0.25 }; frame()")
    p = _sample(lua).companion.partner
    assert p.pos == (9950.0, 925.0) and p.pos_source == "map"
    lua.execute("PX = 5; INST = 0; frame()")
    assert _sample(lua).companion.partner.pos is None
    lua.execute("COMBAT = false; T = T + 1; AURAS.party1[1].name = SECRET_FLAG; frame()")
    assert _sample(lua).companion.partner.auras is None
    lua.execute("PARTNER = false; frame()")
    assert _sample(lua).companion.partner is None


def test_cast_events_name_the_spell(lua):  # noqa: F811
    lua.execute(WORLD + """
        emit_event("UNIT_SPELLCAST_SUCCEEDED", "player", "g", 5176)
        emit_event("UNIT_SPELLCAST_SUCCEEDED", "party1", "g", 774)
        emit_event("UNIT_SPELLCAST_INTERRUPTED", "player", "g", 5185)
        frame()
    """)
    c = _sample(lua).companion
    assert (c.last_ok.seq, c.last_ok.spell) == (1, "Wrath")
    assert (c.last_failed.seq, c.last_failed.spell) == (1, "Healing Touch")


def test_offers_rotate_and_buttons_step(lua):  # noqa: F811
    lua.execute(WORLD + """
        QUESTS = {
          { questID = 456, title = "The Balance of Nature" },
          { questID = 458, title = "The Woodland Protector" },
        }
        GossipFrame.IsShown = function() return true end
        C_GossipInfo = {
          GetAvailableQuests = function() return QUESTS end,
          SelectAvailableQuest = function(id) OPENED = id end,
        }
    """)
    reader = CompanionReader()

    def sample(t):
        lua.globals().T = t
        lua.execute("frame()")
        image, origin = _lua_image(lua)
        words = read_words(image, origin)
        return reader.feed(tuple(words[COMPANION:]), words[COUNTER]).dialog

    first = sample(2000.0)
    assert first.stage == "gossip" and first.offers is None and first.offer_count == 2 and first.cursor == 1
    assert first.is_partner_target is True and first.npc_guid == guid_hash("Creature-0-1-2-3-2079-00000A")
    second = sample(2000.1)
    assert [(o.id, o.title) for o in second.offers] == [
        (456, "The Balance of Nature"), (458, "The Woodland Protector")]
    lua.execute("NS.offerNext()")
    assert sample(2000.2).cursor == 2
    lua.execute("NS.offerOpen(); NS.offerAccept()")
    assert lua.globals().OPENED == 458 and lua.globals().ACCEPTED is None
    lua.execute("""
        QuestFrame = { IsShown = function() return true end }
        QuestFrameDetailPanel = { IsVisible = function() return true end }
        function GetQuestID() return 458 end
        function GetTitleText() return "The Woodland Protector" end
        function AcceptQuest() ACCEPTED = 458 end
    """)
    detail = sample(2000.3)
    assert (detail.stage, detail.quest_id, detail.title) == ("detail", 458, "The Woodland Protector")
    lua.execute("NS.offerAccept()")
    assert lua.globals().ACCEPTED == 458


HAND_IN = WORLD + """
    MONEY, ABLE, CHOICES, LOADED = 0, true, {
      { "Oak Staff", 2, 10, 900 }, { "Trail Vest", 4, 2, 310 }, { "Linen Wraps", 4, 1, 150 },
    }, true
    function GetQuestMoneyToGet() return MONEY end
    function IsQuestCompletable() return ABLE end
    function CompleteQuest() DID = "continue" end
    function GetQuestReward(i) DID = "reward " .. i end
    function GetNumQuestChoices() return #CHOICES end
    function GetQuestItemInfo(kind, i) return CHOICES[i][1], 1, 1, 2, i ~= 3 end
    function GetQuestItemLink(kind, i) return "item:" .. i end
    C_Item.GetItemInfoInstant = function(link)
      local row = CHOICES[tonumber(link:sub(6))]
      if LOADED and row then return 100, "t", "s", "slot", 1, row[2], row[3] end
    end
    C_Item.GetItemInfo = function(link)
      local row = CHOICES[tonumber(tostring(link):match("^item:(%d+)$") or 0)]
      if row then return row[1], link, 2, 12, 5, "t", "s", 1, "slot", 1, row[4] end
    end
    QuestFrame = { IsShown = function() return true end }
    function GetQuestID() return 456 end
    function GetTitleText() return "The Balance of Nature" end
    function page(name)
      QuestFrameProgressPanel, QuestFrameRewardPanel = nil, nil
      _G[name] = { IsVisible = function() return true end }
    end
"""


def _dialogs(lua, times, reader=None):  # noqa: F811
    reader = reader or CompanionReader()
    for t in times:
        lua.globals().T = t
        lua.execute("frame()")
        image, origin = _lua_image(lua)
        words = read_words(image, origin)
        yield reader.feed(tuple(words[COMPANION:]), words[COUNTER]).dialog


def test_finished_quests_are_listed_and_opened(lua):  # noqa: F811
    lua.execute(HAND_IN + """
        GossipFrame.IsShown = function() return true end
        C_GossipInfo = {
          GetAvailableQuests = function() return { { questID = 458, title = "New" } } end,
          GetActiveQuests = function()
            return { { questID = 456, title = "Done", isComplete = true }, { questID = 459, title = "Open" } }
          end,
          SelectAvailableQuest = function(id) OPENED = "new " .. id end,
          SelectActiveQuest = function(id) OPENED = "active " .. id end,
        }
    """)
    *_, last = _dialogs(lua, (2000.0, 2000.1, 2000.2))
    assert [(o.id, o.turn_in, o.complete) for o in last.offers] == [
        (458, False, False), (456, True, True), (459, True, False)]
    lua.execute("NS.offerNext(); NS.offerOpen()")
    assert lua.globals().OPENED == "active 456"


def test_progress_page_continues_only_when_free_and_finished(lua):  # noqa: F811
    lua.execute(HAND_IN + "page('QuestFrameProgressPanel'); ABLE = false; NS.resurrectOrHandIn()")
    (unfinished,) = _dialogs(lua, (2000.0,))
    assert (unfinished.stage, unfinished.quest_id, unfinished.completable) == ("progress", 456, False)
    assert lua.globals().DID is None
    lua.execute("ABLE, MONEY = true, 500; NS.resurrectOrHandIn()")
    (costly,) = _dialogs(lua, (2001.0,))
    assert costly.costs_money and lua.globals().DID is None
    lua.execute("MONEY = 0; NS.resurrectOrHandIn()")
    assert lua.globals().DID == "continue"


def test_rewards_carry_item_types_and_the_marked_one_is_taken(lua):  # noqa: F811
    lua.execute(HAND_IN + "page('QuestFrameRewardPanel'); LOADED = false")
    *_, waiting = _dialogs(lua, (2000.0, 2000.1, 2000.2))
    assert waiting.reward_count == 3 and waiting.rewards is None
    lua.execute("LOADED = true")
    *_, page = _dialogs(lua, (2001.0, 2001.1, 2001.2))
    staff, vest, wraps = page.rewards
    assert (vest.name, vest.item_class, vest.item_subclass, vest.usable) == ("Trail Vest", 4, 2, True)
    assert (staff.price, staff.level, staff.quality, wraps.usable) == (900, 12, 2, False)
    assert page.reward_cursor == 1
    lua.execute("NS.offerNext()")
    (moved,) = _dialogs(lua, (2002.0,))
    assert moved.reward_cursor == 2
    lua.execute("NS.resurrectOrHandIn()")
    assert lua.globals().DID == "reward 2"
    lua.execute("CHOICES = {}; NS.resurrectOrHandIn()")
    (empty,) = _dialogs(lua, (2003.0,))
    assert empty.rewards == () and lua.globals().DID == "reward 0"


def test_life_buttons_and_popups(lua):  # noqa: F811
    lua.execute(WORLD + """
        function RepopMe() DID = "release" end
        function RetrieveCorpse() DID = "reclaim" end
        function AcceptResurrect() DID = "resurrect" end
        C_DeathInfo = { GetCorpseMapPosition = function() return { x = 0.1, y = 0.2 } end }
        StaticPopup1.which = "DEATH"; S.popup = true; frame()
        NS.releaseOrReclaim(); NS.resurrectOrHandIn()
    """)
    assert lua.globals().DID is None  # Alive: neither key does anything.
    assert _sample(lua).companion.popup == "death"
    lua.execute("S.dead = true; NS.releaseOrReclaim()")
    assert lua.globals().DID == "release"
    lua.execute("S.dead, S.ghost = false, true; NS.releaseOrReclaim(); StaticPopup1.which = 'RECOVER_CORPSE'; frame()")
    c = _sample(lua).companion
    assert lua.globals().DID == "reclaim" and c.popup == "recover_corpse" and c.corpse == (9990.0, 920.0)


def test_damage_and_older_addon_leave_the_core_alone(lua):  # noqa: F811
    lua.execute(WORLD + "frame()")
    image, origin = _lua_image(lua)
    words = read_words(image, origin)
    assert len(words) == N_CELLS and decode(words, {}).companion is not None
    broken = list(words)
    broken[COMPANION + 60] ^= 1
    assert decode(broken, {}).companion is None and decode(broken, {}).player.level == 16
    assert decode(words[:COMPANION], {}).companion is None
    lua.execute("function GetZoneText() error('boom') end; C_Spell = nil; frame()")
    assert _sample(lua).companion.zone is None
    lua.execute("NS.paintCompanion = function() error('boom') end; frame()")
    state = _sample(lua)
    assert state.companion is None and state.player.level == 16


def test_layout_is_in_bounds_without_overlap():
    rects = [cell_rect((4, 200), i) for i in range(N_CELLS)]
    assert len({r[:2] for r in rects}) == N_CELLS
    assert min(r[1] for r in rects) == 200 - STRIP_H + 8 and max(r[0] + r[2] for r in rects) == 4 + 664
    for top, height in ((bar_rect((4, 200), k)[1], bar_rect((4, 200), k)[3]) for k in range(5)):
        assert all(y + h <= top or y >= top + height for _, y, _, h in rects)


def test_spell_order_matches_the_addon(lua):  # noqa: F811
    source = lua.globals().COMPANION_SRC
    block = source.split("local SPELLS = {", 1)[1].split("}", 1)[0]
    assert tuple(part.strip().strip('"') for part in block.replace("\n", " ").split(",") if part.strip()) == SPELLS


@pytest.mark.parametrize("count", [0, 118, 145, 147])
def test_wrong_size_is_rejected(count):
    assert CompanionReader().feed((0,) * count, 0) is None
