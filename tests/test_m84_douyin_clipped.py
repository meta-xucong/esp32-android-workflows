from unittest import TestCase
from test_m83_grouped_text import bubble,chat,messages,native


def clipped(owner=True,w=1080,top_cut=40):
    tree,block=chat(w,round(w*2400/1080))
    y0=native.bounds(block)[1]
    y=round(y0*1080/w)-top_cut
    head=bubble(block,"first",y,w=w,owner=owner)
    for v in (head,*head):
        l,t,r,b=native.bounds(v)
        v.set("bounds",f"[{l},{max(t,y0)}][{r},{b}]")
    second=bubble(block,"second",y+117,avatar=False,owner=owner,w=w,height=167)
    return tree,head,second


class Product(TestCase):
    def test_panel_crops_previous_outbound(self):
        tree,_,_=clipped()
        self.assertEqual([(v["actor"],v.get("text")) for v in messages(tree)],
                         [("operator","first"),("operator","second")])


class Compatibility(TestCase):
    def test_proportional_bubble(self):
        for w in (720,1080,1440):
            for cut in (12,24,40):
                tree,_,_=clipped(False,w,top_cut=cut)
                self.assertEqual([r["actor"] for r in messages(tree)],["customer","customer"])


class Counterexamples(TestCase):
    def test_partial_avatar_cannot_hide_different_padding(self):
        for mode in ("gone","padding","middle","label"):
            tree,head,second=clipped()
            if mode=="gone":head.remove(head[0])
            elif mode=="padding":
                l,t,r,b=native.bounds(second[-1])
                second[-1].set("bounds",f"[{l},{t+16}][{r},{b}]")
            elif mode=="middle":
                block=next(n for n in tree.iter("node") if native.rid(n)=="v5d")
                l,t,r,b=native.bounds(block)
                block.set("bounds",f"[{l},{t-7}][{r},{b}]")
            else:head[0].set("content-desc","")
            self.assertEqual(messages(tree)[-1]["actor"],"unknown",mode)
