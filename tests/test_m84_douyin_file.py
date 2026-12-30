"""Anonymized native file card mixed into a flat Douyin thread."""
from unittest import TestCase
from test_m83_grouped_text import PKG,TARGET,bubble,chat,messages,n,native
from phoneflow import social_media_reply as media
from phoneflow.publishing import TargetUnavailable


def fixture(w=1080,owner=True,stamp=True):
    tree,block=chat(w,round(2400*w/1080))
    bubble(block,"old",350,w=w)
    def add(p,kind,box,rid="",text="",desc=""):
        coords="[{},{}][{},{}]".format(*(round(v*w/1080) for v in box))
        return n(p,PKG,"android.widget."+kind,coords,rid,text,desc)
    rect=(0,600 if stamp else 675,1080,917)
    row=add(block,"FrameLayout",rect)
    shell=add(row,"ViewGroup",rect)
    if stamp:
        date=add(shell,"LinearLayout",(0,600,1080,675),"l5-")
        add(date,"TextView",(483,600,597,651),"smm","昨天")
    x=149 if owner else 159
    box=(x,675,x+772,917)
    body=add(shell,"ViewGroup",(36,675,921,917) if owner else (159,675,1044,917),"m5y")
    for kind,key in (("LinearLayout","fn+"),("FrameLayout","dtl"),("LinearLayout","content_layout"),("ViewGroup","d+v")):
        body=add(body,kind,box,key)
    add(body,"ImageView",(x,675,x+242,917),"lq6")
    add(body,"ImageView",(x+80,741,x+162,851),"lq8")
    add(body,"TextView",(x+275,697,x+739,753),"vu2","demo.png")
    add(body,"TextView",(x+275,764,x+428,812),"f1r","13.91 KB")
    add(body,"View",(x+275,833,x+739,834),"fqx")
    footer=add(body,"LinearLayout",(x+275,855,x+739,896),"z_r")
    add(footer,"ImageView",(x+275,859,x+308,892),"z_o")
    add(footer,"TextView",(x+319,855,x+739,896),"z_l","文件")
    x=945 if owner else 36
    avbox=(x,675,x+99,774)
    av=add(shell,"FrameLayout",avbox,"dth")
    add(av,"Button",avbox,"dti",desc=("operator" if owner else TARGET)+"的头像")
    return tree,block,row


class Product(TestCase):
    def test_file_splits_turns_and_cannot_prove_a_text_submission(self):
        tree,block,row=fixture()
        data=messages(tree)
        self.assertEqual((data[-1]["actor"],data[-1]["kind"]),("operator","file"))
        self.assertNotIn("demo.png",str(data))
        self.assertIsNone(media.receipt_index(media.signature(data),media.signature(data[:-1]),"文件"))
        with self.assertRaises(TargetUnavailable):media.current_turn(data)
        bubble(block,"new",1000)
        self.assertEqual([r["text"] for r in media.current_turn(messages(tree))],["new"])


class Compatibility(TestCase):
    def test_scaled_incoming_is_unopened_attachment(self):
        for w in (720,1080,1216,1440):
            tree,_,_=fixture(w,owner=False,stamp=False)
            item=messages(tree)[-1]
            self.assertEqual((item["actor"],item["kind"]),("customer","file"))
            self.assertNotIn("point",item)
            self.assertNotIn("preview_rect",item)
            with self.assertRaises(TargetUnavailable):media.current_turn(messages(tree))

    def test_signature_excludes_date_and_detects_different_documents(self):
        tree,block,row=fixture()
        before=media.signature(messages(tree))
        ids={native.rid(x):x for x in row.iter("node")}
        ids["smm"].set("text","周日")
        self.assertEqual(before,media.signature(messages(tree)))
        for key,value in (("f1r","14 KB"),("vu2","next.png")):
            current=ids[key].get("text")
            ids[key].set("text",value)
            self.assertNotEqual(before,media.signature(messages(tree)))
            ids[key].set("text",current)

    def test_card_interrupts_continuation(self):
        tree,block,_=fixture()
        bubble(block,"stray",927,avatar=False,owner=True)
        self.assertEqual(messages(tree)[-1]["actor"],"unknown")


class Counterexamples(TestCase):
    def test_conflicting_rows_remain_unknown(self):
        for what in ("direction","avatar","duplicate","label","package","disabled","hidden","filename",
                     "partial","action","size","extra","caption","swapped","offscreen","embedded"):
            tree,block,row=fixture()
            ids={native.rid(x):x for x in row.iter("node")}
            if what=="direction":ids["dti"].set("content-desc",TARGET+"的头像")
            elif what=="avatar":ids["dth"].remove(ids["dti"])
            elif what=="duplicate":row[0].append(ids["dth"])
            elif what=="label":ids["z_l"].set("text","视频")
            elif what=="package":ids["lq6"].set("package","other")
            elif what=="disabled":ids["dti"].set("enabled","false")
            elif what=="hidden":ids["content_layout"].set("visible-to-user","false")
            elif what=="filename":ids["vu2"].set("text"," ")
            elif what=="partial":ids["vu2"].set("bounds","[0,1][3,9]")
            elif what=="action":ids["d+v"].append(ids["dti"])
            elif what=="size":ids["f1r"].set("text","重新发送")
            elif what=="extra":row[0].append(ids["m5y"])
            elif what=="caption":ids["z_r"].append(ids["vu2"])
            elif what=="swapped":ids["vu2"].set("bounds",ids["f1r"].get("bounds"))
            elif what=="offscreen":block.set("bounds","[0,240][1080,900]")
            elif what=="embedded":ids["vu2"].append(ids["lq8"])
            self.assertEqual(messages(tree)[-1]["actor"],"unknown",what)
