"""Offline reconciliation tests; no live Herdr or external API calls."""

import copy
from pathlib import Path
import unittest
from unittest.mock import patch

import follow

ROOT = Path(__file__).resolve().parent


def pane(identity, terminal, tab, label=None, root=ROOT):
    return {"pane_id": identity, "terminal_id": terminal, "tab_id": tab,
            "label": label, "cwd": str(root), "agent_status": "unknown"}


class FakeHerdr:
    root = ROOT
    plugin_id = "test.panels"

    def __init__(self):
        self.focus = "w2:t1"
        self.panes = [pane("w1:p1", "main1", "w1:t1"), pane("w2:p1", "main2", "w2:t1"),
                      pane("w3:p1", "main3", "w3:t1"),
                      pane("w1:p2", "calendar", "w1:t1", "Meetings"),
                      pane("w1:p3", "sites", "w1:t1", "Site Watch"),
                      pane("w1:p4", "pulse", "w1:t1", "Vartex Pulse"),
                      pane("w1:p5", "prs", "w1:t1", "PRs"),
                      pane("w1:p6", "projects", "w1:t1", "Projects"),
                      pane("w1:p7", "boarding", "w1:t1", "On/Offboarding")]
        self.calls, self.zoomed, self.race = [], set(), False

    def snapshot(self):
        layouts = []
        for tab in {p["tab_id"] for p in self.panes}:
            entries = [{"pane_id":p["pane_id"], "rect":{"x":0,"y":0,"width":146,"height":48}}
                       for p in self.panes if p["tab_id"] == tab]
            layouts.append({"tab_id":tab,"zoomed":tab in self.zoomed,
                            "area":{"width":146,"height":48},"panes":entries})
        return copy.deepcopy({"focused_tab_id":self.focus,"panes":self.panes,"layouts":layouts})

    def call(self, *args):
        self.calls.append(args)
        if args[:2] == ("pane", "process-info"):
            return {"process_info":{"shell_pid":100,"foreground_processes":[{"pid":100,"name":"powershell.exe"}]}}
        if args[:2] == ("pane", "move"):
            source = next(p for p in self.panes if p["pane_id"] == args[2])
            destination = args[args.index("--tab")+1]
            source["tab_id"] = destination
            source["pane_id"] = destination.split(":")[0]+":p"+str(len(self.calls)+10)
            if self.race:
                self.focus, self.race = "w3:t1", False
            return {"move_result":{"changed":True,"pane":copy.deepcopy(source)}}
        if args[:3] == ("plugin", "pane", "open"):
            key = args[args.index("--entrypoint")+1]
            anchor = next(p for p in self.panes if p["pane_id"] == args[args.index("--target-pane")+1])
            created = pane("new:p"+str(len(self.calls)), "new-"+key, anchor["tab_id"], follow.PANES[key])
            self.panes.append(created)
            return {"plugin_pane":{"pane":copy.deepcopy(created)}}
        return {}


class FollowTests(unittest.TestCase):
    def test_move_pair_and_repeated_events_do_not_duplicate(self):
        api, state = FakeHerdr(), {}
        self.assertEqual(follow.reconcile(api,state),"ready")
        self.assertEqual(len(api.calls),6)
        self.assertTrue(all("--no-focus" in call for call in api.calls))
        self.assertEqual(state,{"today":"calendar","sites":"sites","pulse":"pulse","prs":"prs","projects":"projects","boarding":"boarding"})
        self.assertEqual(follow.reconcile(api,state),"ready")
        self.assertEqual(len(api.calls),6)
        self.assertEqual(len(api.panes),9)

    def test_column_is_divided_evenly(self):
        api=FakeHerdr(); api.panes=api.panes[:3]
        follow.reconcile(api,{})
        resizes=[c for c in api.calls if c[:2]==("pane","resize")]
        self.assertEqual([c[c.index("--direction")+1] for c in resizes][1:],["up","up","up","up"])
        self.assertEqual([round(float(c[c.index("--amount")+1]),3) for c in resizes][1:],[0.333,0.3,0.25,0.167])

    def test_moved_panels_get_even_ratios(self):
        api,state=FakeHerdr(),{}
        follow.reconcile(api,state)
        ratios=[float(c[c.index("--ratio")+1]) for c in api.calls if c[:2]==("pane","move")][1:]
        self.assertEqual([round(r,3) for r in ratios],[0.167,0.2,0.25,0.333,0.5])

    def test_registry_uses_stable_terminal_ids_after_rename(self):
        api=FakeHerdr(); api.panes[3]["label"]="Custom label"
        self.assertEqual(follow.reconcile(api,{"today":"calendar","sites":"sites","pulse":"pulse","prs":"prs","projects":"projects","boarding":"boarding"}),"ready")
        self.assertEqual(len(api.calls),6)

    def test_legacy_pulse_label_is_adopted_and_renamed(self):
        api=FakeHerdr(); api.panes[5]["label"]="Pulse"
        self.assertEqual(follow.reconcile(api,{}),"ready")
        self.assertIn(("pane","rename","w1:p4","Vartex Pulse"),api.calls)
        self.assertFalse(any(c[:3]==("plugin","pane","open") for c in api.calls))

    def test_missing_pair_is_opened_once(self):
        api=FakeHerdr(); api.panes=api.panes[:3]
        self.assertEqual(follow.reconcile(api,{}),"ready")
        opens=[c for c in api.calls if c[:3]==("plugin","pane","open")]
        self.assertEqual(len(opens),6)

    def test_focus_race_reconciles_latest_tab(self):
        api=FakeHerdr(); api.race=True
        self.assertEqual(follow.reconcile(api,{}),"ready")
        self.assertTrue(all(p["tab_id"]=="w3:t1" for p in api.panes if p["terminal_id"] in ("calendar","sites")))

    def test_zoom_preserves_user_layout(self):
        api=FakeHerdr(); api.zoomed.add("w1:t1")
        self.assertEqual(follow.reconcile(api,{}),"zoomed")
        self.assertEqual(api.calls,[])

    def test_partial_move_is_repaired_above_sites(self):
        api=FakeHerdr(); api.panes[4]["tab_id"]="w2:t1"; api.panes[4]["pane_id"]="w2:p3"
        self.assertEqual(follow.reconcile(api,{}),"ready")
        self.assertIn("--split",api.calls[0])
        self.assertEqual(api.calls[0][api.calls[0].index("--split")+1],"down")
        self.assertEqual(api.calls[1][:2],("pane","swap"))

    def test_missing_middle_panel_is_stacked_below_the_top(self):
        api=FakeHerdr()
        for index in (3,5,6,7,8):
            api.panes[index]["tab_id"]="w2:t1"; api.panes[index]["pane_id"]="w2:x"+str(index)
        self.assertEqual(follow.reconcile(api,{}),"ready")
        self.assertEqual(len(api.calls),1)
        call=api.calls[0]
        self.assertEqual(call[call.index("--target-pane")+1],"w2:x3")
        self.assertEqual(call[call.index("--split")+1],"down")

    def test_unrelated_label_is_not_adopted(self):
        api=FakeHerdr(); api.panes[3]["cwd"]=str(ROOT.parent)
        found=follow.locate(api.snapshot(),{},ROOT)
        self.assertNotIn("today",found)

    def test_startup_resumes_idle_restored_provider_shells(self):
        api=FakeHerdr()
        with patch.object(follow,"shell_has_children",return_value=False):
            follow.resume_restored_panels(api,{})
        runs=[c for c in api.calls if c[:2]==("pane","run")]
        self.assertEqual(len(runs),6)
        self.assertTrue(any("boarding.py" in c[3] for c in runs))
        self.assertTrue(any("pulls.py" in c[3] for c in runs))
        self.assertTrue(any("projects.py" in c[3] for c in runs))
        self.assertTrue(any("panel.py" in c[3] for c in runs))
        self.assertTrue(any("site_watch.py" in c[3] for c in runs))
        self.assertTrue(any("pulse.py" in c[3] for c in runs))

    def test_startup_never_submits_to_busy_shells(self):
        api=FakeHerdr()
        with patch.object(follow,"shell_has_children",return_value=True):
            follow.resume_restored_panels(api,{})
        self.assertFalse(any(c[:2]==("pane","run") for c in api.calls))

    def test_right_column_width_follows_recorded_content(self):
        api=FakeHerdr(); snap=api.snapshot()
        layout=next(x for x in snap["layouts"] if x["tab_id"]=="w2:t1")
        layout["panes"][0]["rect"]["width"]=73
        _,ratio=follow.select_anchor(snap,"w2:t1",set())
        self.assertAlmostEqual(ratio,1-24/73)
        _,ratio=follow.select_anchor(snap,"w2:t1",set(),30)
        self.assertAlmostEqual(ratio,1-30/73)
        _,ratio=follow.select_anchor(snap,"w2:t1",set(),200)
        self.assertAlmostEqual(ratio,1-48/73)


if __name__ == "__main__":
    unittest.main()
