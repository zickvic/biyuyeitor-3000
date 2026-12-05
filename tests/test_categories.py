from types import SimpleNamespace
import pytest
from app.categories import classify, validate_category, validate_rule, breakdown
from app.web import app
from fastapi.testclient import TestClient

C={'id':1,'name':'Comida','kind':'expense','color':'#123456','icon':'food'}
D={'id':2,'name':'Otros','kind':'expense','color':'#123456','icon':'other'}
def meta(assignments=()): return {'categories':[C,D],'rules':[{'id':1,'category_id':1,'pattern':'cafe','priority':10},{'id':2,'category_id':2,'pattern':'cafe','priority':20}],'assignments':assignments}
def journal(kind='expense'): return SimpleNamespace(id='j',kind=kind,description='CAFÉ local')
def test_rule(): assert classify(journal(),meta())==(C,'rule')
def test_override(): assert classify(journal(),meta([{'journal_id':'j','category_id':2}]))==(D,'manual')
def test_explicit_none(): assert classify(journal(),meta([{'journal_id':'j','category_id':None}]))==(None,'manual')
@pytest.mark.parametrize('kind',['income','transfer','card_payment','yield','opening'])
def test_kind(kind): assert classify(journal(kind),meta())[0] is None
def test_validation():
 assert validate_category(C)['p_name']=='Comida'
 assert validate_rule({'pattern':'CAFÉ','category_id':1})['p_pattern']=='cafe'
 with pytest.raises(ValueError): validate_rule({'pattern':'x','category_id':1})
def test_breakdown():
 r=breakdown([{'kind':'expense','amount':'10.01','category':C},{'kind':'expense','amount':'2.02','category':C},{'kind':'transfer','amount':'50'}]);assert r[0]['amount']=='12.03' and len(r)==1
def test_auth():
 c=TestClient(app);assert c.get('/api/categories').status_code==401;assert c.post('/api/categories',json={}).status_code==401
