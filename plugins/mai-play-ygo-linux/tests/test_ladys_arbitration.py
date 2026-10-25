"""Resource warnings must not hide unrelated valid continuation guidance."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from duel.brain_bridge import _ladys_conflicts_with_fixed


def question(code, operation, description=0):
    return {"kind": "idle_action", "option": "7;action", "action_card": f"7;{code};{operation};{description}"}


def test_low_cost_lady_supersedes_changeover_but_not_threat_response():
    plan = {"status": "opportunity", "supersedes_fixed_route": True}
    fixed = [{"index": "7"}]
    assert _ladys_conflicts_with_fixed(question(40110009, "Activate", 40110009*16), plan, fixed)
    assert not _ladys_conflicts_with_fixed(question(24299458, "Activate"), plan, fixed)


def test_resource_warning_preserves_spheres_and_set_continuations():
    plan = {"status": "resource_risk", "supersedes_fixed_route": True}
    fixed = [{"index": "7"}]
    assert _ladys_conflicts_with_fixed(question(48658295, "SpSummon"), plan, fixed)
    assert _ladys_conflicts_with_fixed(question(40110009, "Activate", 40110009*16+1), plan, fixed)
    assert not _ladys_conflicts_with_fixed(question(24361622, "SpSummon"), plan, fixed)
    assert not _ladys_conflicts_with_fixed(question(10045474, "SetSpell"), plan, fixed)


def test_material_intent_does_not_invent_definite_selection():
    q = {"kind": "select_card", "option": "1;88453933;green;500;1700;0;4;0"}
    plan = {"status": "material_intent", "supersedes_fixed_route": True, "recommendations": []}
    assert not _ladys_conflicts_with_fixed(q, plan, [{"index": "1"}])


def test_mixed_recommendations_do_not_hide_the_valid_spheres_action():
    q = {"kind": "idle_action", "option": "1;Lady\n2;Spheres",
         "action_card": "1;48658295;SpSummon;0\n2;24361622;SpSummon;0"}
    plan = {"status": "resource_risk", "supersedes_fixed_route": True}
    assert not _ladys_conflicts_with_fixed(q, plan, [{"index": "1"}, {"index": "2"}])


def test_known_selection_only_suppresses_disjoint_current_indices():
    q = {"kind": "select_card", "option": "1;32600024;black;500;1800;0;4;0\n2;48658295;lady;2000;3000;0;4;1"}
    plan = {"status": "recycle", "supersedes_fixed_route": True, "recommendations": [{"index": "1"}]}
    assert _ladys_conflicts_with_fixed(q, plan, [{"index": "2"}])
    assert not _ladys_conflicts_with_fixed(q, plan, [{"index": "1"}])
    assert not _ladys_conflicts_with_fixed(q, plan, [{"index": "99"}])
