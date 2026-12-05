import json
import sys
import hashlib

from cohort.private_tools import classify, profile
from scripts.private_run import disclosure, reviewed_packet, run


def test_invented_profile_and_differences(tmp_path):
    a,b = (tmp_path/p for p in ('a.csv','b.csv'))
    a.write_text('s,y,x,b\nA,2010,NA,0\nA,2012,1,2\nB,2011,9,3\n')
    b.write_text('s,y,x,b\nA,2010,,0.0\nA,2012,2,2\nC,2013,9,3\n')
    info = profile(a,'s','y')
    assert info['file']['rows']==3 and all(row['stock']=='A' and row['gaps']==[2011] for row in info['series'])
    result = classify(a,b,['s','y'],['x','b'])
    assert result['counts']==dict.fromkeys(['state differs','format differs','number differs','row extra','row missing'],1)
    assert all(set(row)=={'file','stock','year','age','column','kind'} for row in result['differences'])


def test_no_unreviewed_disclosure(tmp_path):
    result = run(tmp_path/'logs',[sys.executable,'-c',"raise ValueError('private-marker')"])
    assert result['exit'] and set(result)=={'exit','log'}
    assert 'private-marker' in (tmp_path/'logs'/result['log']).read_text() and 'private-marker' not in json.dumps(result)
    result = run(tmp_path/'logs',['/not/an/invented/program'])
    assert result['exception']=='FileNotFoundError' and result['frames'] and '/not/' not in json.dumps(result)
    bind = dict(recipient_use='synthetic',inputs='fixture',comparator='none',prior_reports='initial')
    candidate={'rows':7}
    assert reviewed_packet(candidate,candidate,bind,bind)==candidate
    assert not reviewed_packet(candidate,candidate,bind,dict(bind,prior_reports='new'))
    assert not reviewed_packet(candidate,{'rows':8},bind,bind)


def test_exception_frame_has_no_private_text(tmp_path):
    src=tmp_path/'example.py'; src.write_text("raise ValueError('hidden example')\n")
    result=run(tmp_path/'logs',[sys.executable,str(src)],sources=[src])
    assert result['frames']==[['example.py',1,'<module>']] and result['exception']=='ValueError'
    assert 'hidden example' not in json.dumps(result)


def test_profile_clearance_binds_whole_packet(tmp_path):
    facts={'file':{'rows':4,'columns':['invented','private-header']},'series':[]}
    context=dict(recipient_use='fixture',inputs='pinned',comparator='fixture',prior_reports='initial')
    review=tmp_path/'review.json'
    review.write_text(json.dumps(dict(kind='profile',packet={'file':{'rows':4}},binding=context)))
    pin=hashlib.sha256(review.read_bytes()).hexdigest()
    assert disclosure(review,pin,facts,context)=={'file':{'rows':4}}
    assert not disclosure(review,pin,dict(facts,file={'rows':1}),context)
    assert not disclosure(review,pin,facts,dict(context,prior_reports='changed'))
    assert not disclosure(review,'0'*64,facts,context)