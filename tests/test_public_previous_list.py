"""Missing image during navigation must not turn a result tile into a tap."""
from tests.test_public_obstacles import Case,pub,setup


def listing(word=setup.OLD):
    tree=setup.toolbar(word=word)
    field=tree.find("node")[1]
    field.set("class","android.widget.TextView")
    field.set("focused","false")
    return tree


class Scene(Case):
    def setUp(self):
        super().setUp()
        self.s.update(stage="seek",candidates=[],keyword=setup.NEW,attempts=0)
        self.phone.layout.return_value=listing()
        pub.vision.observe.side_effect=pub.LayoutUnavailable()


class Product(Scene):
    def test_same_task_can_leave_previous_search_when_frame_missing(self):
        self.flow(("ui.leave",{}))
        self.assertEqual(self.s["left_list_round"],self.s["round"])
        self.assertEqual(self.s["keyword"],setup.NEW)
        self.assertEqual(self.s["stage"],"seek")
        self.assertEqual([a[0] for a in self.radio.ops],["tap"])
        self.assertFalse(self.job.previous_list(listing()))
        self.assertIsNone(self.b.provider.requests[-1]["last_result"])


class Compatibility(Scene):
    def test_wait_does_not_spend_the_back_action(self):
        with self.assertRaisesRegex(pub.LinkError,"observe"):self.flow(("ui.wait",{}))
        self.assertNotIn("left_list_round",self.s)
        self.assertFalse(self.radio.ops)
        self.assertTrue(self.job.previous_list(listing()))


class Counterexamples(Scene):
    def test_no_editor_other_query_or_changed_target(self):
        self.phone._hid_modal_hint=False
        self.assertTrue(self.job.previous_list(listing()))
        for t in (setup.toolbar(),listing("unrelated"),listing(setup.NEW)):
            self.assertFalse(self.job.previous_list(t))
        self.phone.layout.side_effect=[listing(),listing("changed")]
        with self.assertRaisesRegex(pub.LinkError,"scene_changed"):self.flow(("ui.leave",{}))
        self.assertFalse(self.radio.ops)

    def test_not_available_after_choice_or_unknown_operation(self):
        self.s["post"]={"ref":"selected"}
        self.assertFalse(self.job.previous_list(listing()))
        self.s.pop("post")
        self.s["flight"]="tap"
        self.assertFalse(self.job.previous_list(listing()))
        self.assertFalse(self.radio.ops)
