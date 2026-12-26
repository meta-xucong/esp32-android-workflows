"""Read-only anonymous Compose comment row, based on observed geometry."""
import unittest
import copy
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


def thread_tree(*, root_present=True, unknown=False, include_fold=True, include_nested=False, fold_offset=0):
    t=tree(); group=t[0]; root_row=group[0]; group.remove(root_row)
    def n(parent, cls, rect, text='', desc='', click=False):
        return ET.SubElement(parent,'node',{'class':cls,'bounds':rect,'text':text,'content-desc':desc,
                            'clickable':str(click).lower(),'package':'com.ss.android.ugc.aweme'})
    if root_present:
        wrapper=n(group,'android.view.View','[48,1125][1080,1656]'); wrapper.append(root_row)
    if unknown:
        n(group,'android.view.View','[0,1656][1080,1674]')
    if include_nested:
        wrap=n(group,'android.view.View','[180,1656][1080,1957]')
        row=n(wrap,'android.view.View','[180,1674][1080,1957]')
        n(row,'android.widget.Button','[180,1674][240,1734]',desc='Another author的头像',click=True)
        n(row,'android.widget.Button','[264,1674][420,1726]',text='Another author',click=True)
        b=n(row,'android.view.View','[264,1726][1032,1868]')
        n(b,'android.widget.TextView','[264,1738][1032,1868]',text='Synthetic nested reply')
        n(row,'android.widget.TextView','[264,1883][365,1935]',text='12-24')
        n(row,'android.widget.TextView','[365,1883][522,1935]',text='Synthetic location')
        n(row,'android.widget.TextView','[570,1883][648,1935]',text='回复',click=True)
        n(row,'android.view.View','[822,1861][936,1957]',click=True)
        n(row,'android.view.View','[936,1861][1062,1957]',click=True)
    if include_fold:
        y=(1957 if include_nested else 1656)+fold_offset
        outer=n(group,'android.view.View',f'[0,{y}][1080,{y+79}]',click=True)
        action=n(outer,'android.view.View',f'[162,{y}][918,{y+79}]',click=True)
        n(action,'android.widget.TextView',f'[264,{y+12}][503,{y+64}]',text='展开2条回复')
    return t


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
    def test_explicitly_read_only_fold_and_root_link(self):
        root=thread_tree()
        rows,folds=ui.discussion(root,'p',allow_compose_folds=True)
        self.assertEqual(len(rows),1);self.assertEqual(folds,[(rows[0][0]['id'],(540,1695))])
        self.assertEqual(ui.discussion(root,'p')[1],[])
        expanded=thread_tree(include_nested=True)
        rows,folds=ui.discussion(expanded,'p',allow_compose_folds=True)
        self.assertEqual(len(rows),2); parent=rows[0][0]; child=rows[1][0]
        self.assertEqual(child['thread_ref'],parent['id']);self.assertIsNone(child['parent_id'])
        self.assertEqual(child['read_scope'],'visible_compose_threads')
        self.assertTrue(all(button is None for _,_,button in rows))
        self.assertEqual(folds[0][0],parent['id'])

    def test_duplicate_root_cannot_authorize_fold(self):
        t=thread_tree(); group=t[0]; group.append(copy.deepcopy(group[0]))
        rows,folds=ui.discussion(t,'p',allow_compose_folds=True)
        self.assertEqual(folds,[])
        self.assertTrue(all(button is None for _,_,button in rows))

    def test_unknown_or_missing_root_never_binds_nested_or_fold(self):
        for opts in ({'root_present':False,'include_nested':True},{'unknown':True,'include_nested':True}):
            rows,folds=ui.discussion(thread_tree(**opts),'p',allow_compose_folds=True)
            self.assertFalse(any(r.get('depth') for r,_,_ in rows));self.assertEqual(folds,[])
        self.assertEqual(ui.discussion(thread_tree(fold_offset=10),'p',allow_compose_folds=True)[1],[])

    def test_reject_ambiguous_or_unsupported_layout(self):
        for opts in ({'bad_name':True},{'partial':True},{'nested':True},{'no_reply':True},
                     {'foreign':True},{'ambiguous':True},{'body_text':'回复 @someone: text'}):
            with self.subTest(opts=opts):
                self.assertEqual(list(ui.comments(tree(**opts),'public-ref')),[])
                self.assertEqual(ui.discussion(tree(**opts),'public-ref'),([],[]))

if __name__ == '__main__':unittest.main()
