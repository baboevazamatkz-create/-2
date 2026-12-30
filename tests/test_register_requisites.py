"""Independent physical-column holdouts for participant-card requisites."""
import copy
import unittest

from server import register_requisites as rr, block_register
from test_letter_requisites import RECIPIENT, OWN, party_data, rows


def valid_account(bik, prefix, correspondent=False):
    for digit in '0123456789':
        value=prefix+digit
        if rr.account_valid(bik,value,correspondent):
            return value
    raise AssertionError('could not construct test account')


def column(name,values,bik,base,x):
    account=valid_account(bik,base+'0'*(19-len(base)))
    corr=valid_account(bik,'301018100'+'0'*10,True)
    lines=[name,'Место нахождения; '+values['Место нахождения'],
           'ОГРН '+values['ОГРН'],'ИНН '+values['ИНН']+' / КПП '+values['КПП'],
           'р/с '+account,'Банк: Учебный банк','к/с '+corr,'БИК '+bik]
    result=rows(lines,x=x)
    for row in result:
        row['numericConfidence']={word:98 for word in row['text'].split() if word.isdigit()}
    return result,account,corr


def page(swap=False):
    recipient,ra,rc=column('ООО «Вектор»',RECIPIENT,'044525111','407028101111',100)
    own,oa,oc=column('ООО «Тестовая Линия»',OWN,'044525222','407028102222',700)
    if swap:
        recipient,own=own,recipient
        for values,x in [(recipient,100),(own,700)]:
            for row in values:
                row['bbox'][0]=x;row['bbox'][2]=x+400
    return {'page':3,'pageSize':[1300,1600],'pageDigest':'test-page','columns':{
        'left':{'region':[40,10,620,1200],'passes':{'6':copy.deepcopy(recipient),'4':copy.deepcopy(recipient)}},
        'right':{'region':[680,10,1260,1200],'passes':{'6':copy.deepcopy(own),'4':copy.deepcopy(own)}}}},(ra,rc,oa,oc)


class RegisterRequisites(unittest.TestCase):
    def test_swapped_columns_and_roles_do_not_change_identity(self):
        for swap in (False,True):
            parsed,(ra,rc,oa,oc)=page(swap)
            parties=party_data()
            result=rr.prove_both(parsed,parties)
            customer=rr.party_for({'kind':'Заказчик','name':'ООО «Вектор»'},parties)
            own=rr.party_for({'kind':'Генподрядчик','name':'ООО «Тестовая Линия»'},parties)
            self.assertEqual(customer['role'],'Подрядчик')
            self.assertEqual(own['role'],'Субподрядчик')
            self.assertNotEqual(result[customer['role']]['ИНН']['value'],result[own['role']]['ИНН']['value'])
            self.assertEqual(result[customer['role']]['Расчётный счёт']['value'],ra)
            self.assertEqual(result[customer['role']]['Корреспондентский счёт']['value'],rc)
            self.assertEqual(result[own['role']]['Расчётный счёт']['value'],oa)
            self.assertEqual(result[own['role']]['Корреспондентский счёт']['value'],oc)
            self.assertIsNone(rr.party_for({'kind':'Подрядчик','name':'ООО «Третья»'},parties))
            self.assertIsNone(rr.party_for({'kind':'Заказчик','name':'Заказчик'},parties,True))

    def test_disagreement_invalid_checksum_and_foreign_entity(self):
        parsed,(ra,_,_,_)=page()
        row=parsed['columns']['left']['passes']['4'][4]
        changed=valid_account('044525111','407028103333'+'0'*7)
        row['text']='р/с '+changed;row['numericConfidence']={changed:99}
        self.assertNotIn('Расчётный счёт',rr.prove_both(parsed,party_data())['Подрядчик'])
        parsed,(ra,_,_,_)=page()
        invalid=ra[:-1]+str((int(ra[-1])+1)%10)
        for mode in ('4','6'):
            row=parsed['columns']['left']['passes'][mode][4]
            row['text']='р/с '+invalid;row['numericConfidence']={invalid:99}
        self.assertNotIn('Расчётный счёт',rr.prove_both(parsed,party_data())['Подрядчик'])
        parsed,_=page()
        for mode in ('4','6'):
            parsed['columns']['left']['passes'][mode][5]['text']='ООО «Чужая организация»'
        out=rr.prove_both(parsed,party_data())['Подрядчик']
        self.assertIn('ИНН',out);self.assertNotIn('Расчётный счёт',out)

    def test_correct_numeric_token_ocr_not_weak_label(self):
        parsed,(ra,_,_,_)=page()
        for mode in ('4','6'):
            parsed['columns']['left']['passes'][mode][4]['confidence']=25
        self.assertEqual(rr.prove_both(parsed,party_data())['Подрядчик']['Расчётный счёт']['value'],ra)
        parsed['columns']['left']['passes']['4'][4]['numericConfidence'][ra]=40
        self.assertNotIn('Расчётный счёт',rr.prove_both(parsed,party_data())['Подрядчик'])

    def test_manual_value_does_not_get_overwritten_by_new_suggestion(self):
        b={'id':'customer','type':'organization','kind':'Заказчик','name':'ООО «Вектор»'}
        values={k:'' for k in block_register.COMPANY};values.update({'Наименование':b['name'],'ИНН':'7700000001'})
        p={'docs':[],'blockRegister':{b['id']:{'binding':block_register.binding(b),'revision':'manual','values':values}}}
        from unittest.mock import patch
        hints={'ИНН':{'value':RECIPIENT['ИНН'],'source':'Договор · стр. 3'},'БИК':{'value':'044525111','source':'Договор · стр. 3'}}
        with patch.object(block_register,'suggestions',return_value=hints):
            result=block_register.read(p,b)
        self.assertEqual(result['values']['ИНН'],'7700000001')
        self.assertEqual(result['values']['БИК'],'044525111')
        self.assertFalse(result['confirmed'])
