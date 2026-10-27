"""Panel service imports real journals and rebuilds label-free prompts locally."""
import importlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from test_lab_store import PACKAGE, sample, GREEN

module=importlib.import_module(PACKAGE+".train.lab")
DecisionLab=module.DecisionLab


@pytest.fixture
def lab(tmp_path):
    plugin=SimpleNamespace(ctx=SimpleNamespace(paths=SimpleNamespace(data_dir=tmp_path)),_card_db=None,
        config=SimpleNamespace(llm=SimpleNamespace(decision_api_enabled=False),
                               combo_knowledge=SimpleNamespace(enabled=False)),
        _unloading=False,_duel_slot=None,_rooms={})
    return DecisionLab(plugin)


def uploaded(lab,record=None,filename="examples.json"):
    return lab.post("/api/lab/import",{"filename":filename,"content":json.dumps([record or sample()],ensure_ascii=False)})


def test_uploaded_example_can_be_labeled_and_inspected_without_model_configuration(lab):
    result=uploaded(lab);sid=result["ids"][0]
    response=lab.post(f"/api/lab/sample/{sid}/label",{"accepted_answers":["1","2"],"note":"人工检查","split":"test"})
    assert response["sample"]["accepted_answers"]==["1","2"]
    detail=lab.get(f"/api/lab/sample/{sid}",{})["sample"]
    assert "board_text" in detail and "候选卡" in detail["choices_text"]
    listing=lab.get("/api/lab",{})
    assert listing["ok"] and listing["counts"]["labeled"]==1 and not listing["model"]["available"]
    assert listing["limits"]["max_calls"]==32


def test_export_runs_real_bridge_and_never_uses_human_label_notes_or_imported_prompt_as_context(lab,monkeypatch):
    record=sample();record.update(answer="RECORDED_ANSWER_NOT_CONTEXT",model_original_answer="RAW_ANSWER_NOT_CONTEXT",
                                  prompt="IMPORTED_PROMPT_MUST_NOT_EXECUTE",notes="IMPORTED_NOTES_NOT_CONTEXT")
    sid=uploaded(lab,record)["ids"][0]
    lab.post(f"/api/lab/sample/{sid}/label",{"accepted_answers":["2","1"],"note":"HUMAN_LABEL_NOT_CONTEXT","split":"train"})
    real_bridge=module.BrainBridge;calls=[]
    class ObservedBridge(real_bridge):
        async def _tick(self):
            calls.append(self)
            return await super()._tick()
    monkeypatch.setattr(module,"BrainBridge",ObservedBridge)
    monkeypatch.setattr(module,"DirectModelClient",lambda *_args,**_kwargs:pytest.fail("export cannot call an API client"))
    response=lab.get("/api/lab/export",{"split":"train"})
    rows=[json.loads(line) for line in response["content"].splitlines()]
    assert response["count"]==len(rows)==len(calls)==1
    assert calls[0].stats.asked==1 and calls[0].stats.answered==0
    prompt=rows[0]["messages"][0]["content"]
    assert "当前局面" in prompt and "候选卡" in prompt and "送去墓地" in prompt
    assert all(marker not in prompt for marker in ("RECORDED_ANSWER_NOT_CONTEXT","RAW_ANSWER_NOT_CONTEXT",
        "IMPORTED_PROMPT_MUST_NOT_EXECUTE","IMPORTED_NOTES_NOT_CONTEXT","HUMAN_LABEL_NOT_CONTEXT","accepted_answers"))
    assert rows[0]["messages"][1]=={"role":"assistant","content":"2"}
    assert rows[0]["metadata"]["accepted_answers"]==["2","1"]
    assert not list((lab.workspace/"lab").glob("export-*"))


def test_export_ignores_unlabeled_rows_and_other_split(lab):
    a=uploaded(lab)["ids"][0]
    b=uploaded(lab,sample("2",turn=3,session="other-game"))["ids"][0]
    uploaded(lab,sample("3",turn=4,session="unlabeled-game"))
    lab.store.label(a,"1",split="train");lab.store.label(b,"2",split="test")
    assert lab.get("/api/lab/export",{"split":"train"})["count"]==1
    assert lab.get("/api/lab/export",{"split":"test"})["count"]==1


def test_export_reused_question_ids_get_fresh_bridges_and_no_previous_output(lab,monkeypatch):
    first=uploaded(lab,sample("1",turn=2,session="same-game"))["ids"][0]
    second=uploaded(lab,sample("1",turn=3,session="same-game"))["ids"][0]
    lab.store.label(first,"1",split="train");lab.store.label(second,"2",split="train")
    bridges=[];real_bridge=module.BrainBridge
    class ObservedBridge(real_bridge):
        async def _tick(self):
            bridges.append(self)
            return await super()._tick()
    monkeypatch.setattr(module,"BrainBridge",ObservedBridge)
    exported=lab.get("/api/lab/export",{"split":"train"})
    rows=[json.loads(line) for line in exported["content"].splitlines()]
    assert len(bridges)==len(rows)==2 and bridges[0] is not bridges[1]
    assert all(len(bridge.history())==1 and bridge.history()[0]["question"]["id"]=="1" for bridge in bridges)
    assert rows[0]["messages"][0]["content"] != rows[1]["messages"][0]["content"]
    assert {row["messages"][1]["content"] for row in rows}=={"1","2"}


def test_pregame_export_rebuilds_deck_preview_without_fake_current_hand(lab):
    record={"question":{"id":"1","kind":"select_turn_order","stage":"pregame","option":"1;先攻\n2;后攻"},
            "deck_counts":{"main":{str(100000+i):1 for i in range(40)},"extra":{},"side":{}}}
    sid=uploaded(lab,record)["ids"][0];lab.store.label(sid,"1",split="train")
    response=lab.get("/api/lab/export",{"split":"train"})
    prompt=json.loads(response["content"])["messages"][0]["content"]
    assert "本局整体卡组预览" in prompt and "主卡组：40 张" in prompt
    assert "先后攻" in prompt and "【实时可见局面】" not in prompt


@pytest.mark.parametrize("filename", ["../secret.json","C:\\secret.json","/etc/passwd.json","file.txt","evil\x00.json"])
def test_uploaded_filename_cannot_supply_a_server_path(lab,filename):
    with pytest.raises(ValueError):uploaded(lab,filename=filename)


def test_upload_content_path_and_unknown_source_id_are_not_read(lab,tmp_path):
    secret=tmp_path/"private.json";secret.write_text(json.dumps([sample()]),encoding="utf-8")
    with pytest.raises(ValueError):lab.post("/api/lab/import",{"filename":"valid.json","content":str(secret)})
    with pytest.raises(ValueError):lab.post("/api/lab/import",{"source_id":str(secret)})
    with pytest.raises(ValueError):lab.post("/api/lab/import",{"source_id":"a"*32})
    assert lab.store.list_samples()["total"]==0


def test_source_inventory_is_bounded_to_real_journals_and_hides_paths(lab,tmp_path):
    root=tmp_path/"brain";root.mkdir()
    records=[{"event":"model_question","question_id":"1","question":sample()["question"]},
             {"event":"model_answer_written","question_id":"1","answer":"2"}]
    target=root/"room_test.decisions.jsonl"
    target.write_text("\n".join(json.dumps(v) for v in records)+"\n",encoding="utf-8")
    (root/"secret.json").write_text("PRIVATE",encoding="utf-8")
    (tmp_path/"outside.decisions.jsonl").write_text("PRIVATE",encoding="utf-8")
    listing=lab.get("/api/lab",{})
    assert len(listing["sources"])==1 and "path" not in listing["sources"][0]
    assert str(tmp_path) not in json.dumps(listing["sources"])
    result=lab.post("/api/lab/import",{"source_id":listing["sources"][0]["id"]})
    assert result["inserted"]==1
    row=lab.store.detail(result["ids"][0]);assert row["recorded_answer"]=="2" and not row["labeled"]


def test_file_symlink_is_not_a_selectable_source(lab,tmp_path):
    root=tmp_path/"brain";root.mkdir()
    outside=tmp_path/"private.decisions.jsonl";outside.write_text("PRIVATE",encoding="utf-8")
    try:(root/"alias.decisions.jsonl").symlink_to(outside)
    except OSError:pytest.skip("Windows symlink creation unavailable")
    assert lab._sources()=={}


def test_brain_directory_symlink_cannot_expand_server_source_scope(lab,tmp_path):
    outside=tmp_path/"outside";outside.mkdir();(outside/"private.decisions.jsonl").write_text("PRIVATE",encoding="utf-8")
    try:(tmp_path/"brain").symlink_to(outside,target_is_directory=True)
    except OSError:pytest.skip("Windows symlink creation unavailable")
    assert lab._sources()=={}


def test_brain_root_link_check_happens_before_enumerating_sources(lab,tmp_path,monkeypatch):
    root=tmp_path/"brain";root.mkdir();(root/"private.decisions.jsonl").write_text("PRIVATE",encoding="utf-8")
    original=Path.is_symlink
    monkeypatch.setattr(Path,"is_symlink",lambda self:self==root or original(self))
    assert lab._sources()=={}


def test_real_saved_duel_journal_imports_and_preserves_original_answers(lab):
    artifact=next((parent/"artifacts"/"latest-duel-audit-20261025"/"snapshot.json"
                   for parent in Path(__file__).resolve().parents
                   if (parent/"artifacts"/"latest-duel-audit-20261025"/"snapshot.json").is_file()),None)
    if artifact is None:pytest.skip("private real-duel audit artifact is not part of public test fixtures")
    records=json.loads(artifact.read_text(encoding="utf-8"))["games"][0]["records"]
    # This is the actual recorded input, not a hand-authored replacement question.
    content="\n".join(json.dumps(record,ensure_ascii=False) for record in records)
    result=lab.post("/api/lab/import",{"filename":"real-recorded-game.jsonl","content":content})
    assert result["inserted"]==52 and result["rejected"]==0 and result["duplicates"]==0
    rows=[lab.store.detail(sid) for sid in result["ids"]]
    assert all(not row["labeled"] and row["accepted_answers"]==[] for row in rows)
    original={str(row["question_id"]):row["answer"] for row in records if row.get("event")=="model_answer_written"}
    assert all(row["recorded_answer"]==original[row["question"]["id"]] for row in rows)
    assert all(row["deck_counts"] is not None for row in rows)
