"""Read-only anonymous Compose comment row, based on observed geometry."""
import unittest
import xml.etree.ElementTree as ET
from phoneflow.adapters import douyin_ui as ui
from phoneflow.adapters.composer import reply_target
from phoneflow.publishing import TargetUnavailable


def tree(*, bad_name=False, partial=False, nested=False, no_reply=False, foreign=False, ambiguous=False, body_text='Synthetic public comment'):
    root=ET.Element('hierarchy')
    def n(parent, cls, rect, text='', desc='', click=False, package='com.ss.android.ugc.aweme'):
        return ET.SubElement(parent,'node',{'class':cls,'bounds':rect,'text':text,'content-desc':desc,
                            'clickable':str(click).lower(),'package':package})
    p=n(root,'android.view.View','[0,0][1080,2324]')
    row=n(p,'android.view.View','[48,1152][1080,1656]' if not nested else '[160,1152][1080,1656]')
    n(row,'android.widget.Button','[48,1152][156,1260]',desc='Other的头像' if bad_name else 'Synthetic author的头像',click=True)
    n(row,'android.widget.Button','[180,1152][336,1204]',text='Synthetic author',click=True)
    body=n(row,'android.view.View','[180,1204][1032,1567]')
    n(body,'android.widget.TextView','[180,1216][450,1277]',text=body_text,package='com.other' if foreign else 'com.ss.android.ugc.aweme')
    if ambiguous:n(body,'android.widget.TextView','[180,1295][450,1390]',text='Different content')
    if partial:return root
    n(row,'android.widget.TextView','[180,1582][289,1634]',text='12-24')
    n(row,'android.widget.TextView','[289,1582][446,1634]',text='Synthetic location')
    n(row,'android.widget.TextView','[494,1582][572,1634]',text='Other' if no_reply else '回复',click=True)
    like=n(row,'android.view.View','[773,1560][936,1656]',click=True)
    n(like,'android.view.View','[803,1581][857,1635]',desc='赞42 未选中')
    n(row,'android.view.View','[936,1560][1062,1656]',click=True)
    return root


class ComposeReadOnly(unittest.TestCase):
    def test_read_but_not_reply_target(self):
        t=tree(); rows=list(ui.comments(t,'public-ref'))
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['text'],rows[0]['likes']),('Synthetic public comment',42))
        self.assertEqual(list(ui.comment_targets(t,'public-ref')),[])
        entries,folds=ui.discussion(t,'public-ref')
        self.assertEqual((len(entries),folds,entries[0][2]),(1,[],None))
        self.assertEqual(entries[0][0]['commenter_name'],'Synthetic author')
        with self.assertRaises(TargetUnavailable):
            reply_target(entries,entries[0][0])
    def test_reject_ambiguous_or_unsupported_layout(self):
        for opts in ({'bad_name':True},{'partial':True},{'nested':True},{'no_reply':True},
                     {'foreign':True},{'ambiguous':True},{'body_text':'回复 @someone: text'}):
            with self.subTest(opts=opts):
                self.assertEqual(list(ui.comments(tree(**opts),'public-ref')),[])
                self.assertEqual(ui.discussion(tree(**opts),'public-ref'),([],[]))

if __name__ == '__main__':unittest.main()
