"""Anonymized XHS current Android 10 public card shape, no private fixture."""
import unittest
import xml.etree.ElementTree as ET
from phoneflow.adapters.xhs_ui import cards


def tree(*, date='12-24', avatar_click=True, reaction_click=True, bad_geometry=False, truncated=False, badge=False, extra=False, reaction_text='42', foreign=False, old_author=False):
    root=ET.Element('hierarchy')
    def n(parent, class_name, bounds, text='', click=False):
        return ET.SubElement(parent,'node',{'package':'com.xingin.xhs','class':'android.widget.'+class_name,
                             'bounds':bounds,'text':text,'clickable':str(click).lower()})
    page=n(root,'FrameLayout','[0,0][1080,2324]')
    card=n(page,'LinearLayout','[15,777][533,1430]',click=True)
    cover=n(card,'RelativeLayout','[15,777][533,1166]')
    n(cover,'ImageView','[15,777][533,1166]')
    n(cover,'TextView','[439,1088][503,1142]','0:12')
    if badge:n(cover,'TextView','[20,800][80,830]','广告')
    if truncated:return root
    n(card,'TextView','[15,1196][533,1310]','Synthetic headline')
    footer=n(card,'RelativeLayout','[15,1310][533,1430]')
    person=n(footer,'LinearLayout','[33,1316][393,1424]')
    n(person,'ImageView','[33,1334][105,1406]',click=avatar_click)
    meta=n(person,'LinearLayout','[111,1316][387,1424]')
    author=n(meta,'TextView','[111,1316][219,1370]' if not bad_geometry else '[50,1316][219,1370]','Synthetic author',click=old_author)
    if foreign:author.set('package','com.example.foreign')
    n(meta,'TextView','[111,1370][203,1424]',date)
    if extra:n(meta,'TextView','[111,1370][203,1424]','ambiguous')
    like=n(footer,'LinearLayout','[393,1328][503,1412]',click=reaction_click)
    n(like,'ImageView','[393,1328][477,1412]')
    n(like,'TextView','[465,1348][503,1392]',reaction_text)
    return root


class XhsAvatarCards(unittest.TestCase):
    def test_new_layout(self):
        rows=list(cards(tree()))
        self.assertEqual(len(rows),1)
        card,point=rows[0]
        self.assertEqual((card['title'], card['author_name'], card['likes'], card['published']),
                         ('Synthetic headline','Synthetic author',42,'12-24'))
        self.assertEqual(point,(274,1253))
    def test_placeholder_without_count_keeps_public_card_but_not_ad(self):
        row,point=next(cards(tree(reaction_text="赞")))
        self.assertEqual((row["author_name"],row["likes"],point),("Synthetic author",None,(274,1253)))
        for invalid in ({"badge":True},{"foreign":True},{"reaction_click":False},{"extra":True}):
            self.assertEqual(list(cards(tree(reaction_text="赞",**invalid))),[])
        for key,value in (("package","unrelated"),("clickable","true")):
            sample=tree(reaction_text="赞")
            sample.find(".//node[@text='赞']").set(key,value)
            self.assertEqual(list(cards(sample)),[])
    def test_legacy_clickable_author_unchanged(self):
        card,point=next(cards(tree(old_author=True)))
        self.assertEqual((card['title'],card['author_name'],card['likes']),('Synthetic headline','Synthetic author',42))

    def test_ambiguous_or_malformed_variant_is_not_a_card(self):
        for mutation in ({'date':'arbitrary label'},{'avatar_click':False},{'reaction_click':False},
                         {'bad_geometry':True},{'truncated':True},{'badge':True},{'extra':True},{'reaction_text':'Follow'},{'foreign':True}):
            with self.subTest(mutation=mutation): self.assertEqual(list(cards(tree(**mutation))),[])

if __name__ == '__main__':unittest.main()
