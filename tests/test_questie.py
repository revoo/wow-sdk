import base64

import cbor2
import pytest

from wow_sdk import QuestieDB


def test_baked_lookup(tmp_path):
    path = tmp_path / "db.toc"
    lines = ["## X-Flavor: Forever", "## X-Mode: baked", "## X-Contract-Version: 6"]

    def add(key, data):
        value = base64.b64encode(cbor2.dumps(data)).decode()
        lines.append(f"## X-{key}: {value}")

    add("Quest-7-S", {1: b"Example", 4: 1})
    add("Quest-7-10", {1: [[51, None, 0]], 3: [[77]]})
    add("Quest-7-3", [[52]])
    add("Npc-51-S", {1: b"Test mob"})
    add("Npc-51-7", {12: [[45.5, 22.0]]})
    add("Item-77-S", [b"Test item", None, None])
    add("Item-77-2", [51])
    lines.extend(["## X-Quest-7-8: ~2~", "## X-Quest-7-8-1: gUNh", "## X-Quest-7-8-2: YmM="])
    path.write_text("\n".join(lines))
    db = QuestieDB(path)
    assert db.quest(7).turn_in[0].id == 52
    assert db.quest(7).description == "abc"
    assert db.npc(51).objective_for == (7,)
    assert db.npc(51).spawns[0].area_id == 12
    assert db.item(77).npc_drops == (51,)
    assert db.item(77).objective_for == (7,)
    assert db.quest(9) is None and db.object(1) is None
    path.write_text("\n".join(lines[:-1]))
    with pytest.raises(ValueError, match="Incomplete"):
        QuestieDB(path).quest(7)
    path.write_text("## X-Flavor: Vanilla")
    with pytest.raises(ValueError, match="Forever"):
        QuestieDB(path)
