"""Provisional register requisites, bound to both exact physical contract parties."""
import re
from collections import OrderedDict
from hashlib import sha256
from threading import Lock
from time import monotonic

from . import letter_requisites as lr, letter_addressee, party_names

_CACHE=OrderedDict()
_LOCK=Lock()
_POLICY='block-register-bilateral-v1'
_FINANCIAL={
    'Расчётный счёт':re.compile(r'^(?:р\s*/\s*с|расч[её]тный сч[её]т)\s*[:№]?\s*(\d{20})$',re.I),
    'Корреспондентский счёт':re.compile(r'^(?:к\s*/\s*с|корреспондентский сч[её]т)\s*[:№]?\s*(\d{20})$',re.I),
    'БИК':re.compile(r'^БИК\s*[:№]?\s*(\d{9})(?:\s+ОКПО\s*[:№]?\s*\d{7,10})?$',re.I),
}
_BANK=re.compile(r'^(?:банк(?: получателя)?|наименование банка|филиал банка|ф-л банка)(?=\s|:|$)\s*:?\s*\S',re.I)
_END=re.compile(r'^(?:генеральный директор|директор|подписант|подпись|представитель|в лице|м\.?\s*п\.?)\b',re.I)


def account_valid(bik,account,correspondent=False):
    """Russian settlement/correspondent-account checksum, bound to the BIK."""
    if not (re.fullmatch(r'04\d{7}',bik) and re.fullmatch(r'\d{20}',account) and len(set(account))>1):
        return False
    prefix='0'+bik[4:6] if correspondent else bik[-3:]
    return sum(int(digit)*(7,1,3)[i%3] for i,digit in enumerate(prefix+account))%10==0


def bank_rows(rows,parties,role):
    """Only the contiguous financial subsection below the proven party heading.

    Explicit labels, no clipped rows, no other entity heading, and no guessing
    unlabeled OCR digits. A bank's legal name may occur only in its bank row.
    """
    found={};seen=set();disputed=set(); previous=None; started=False
    allowed=next(lr.aliases(p) for p in parties if p['role']==role)
    def add(key,value,group,minimum=60):
        if key in seen:
            disputed.add(key)
        seen.add(key)
        if any(r['clipped'] for r in group):
            return
        confidence=group[0].get('numericConfidence',{}).get(value,group[0]['confidence']) if key in _FINANCIAL else min(r['confidence'] for r in group)
        if confidence>=minimum:
            found[key]={'value':value,**lr.evidence(group)}
    for i,row in enumerate(rows):
        text=lr.compact(row['text']); match=next(((k,m) for k,rx in _FINANCIAL.items() if (m:=rx.fullmatch(text))),None)
        bank=bool(_BANK.match(text))
        if _END.match(text):
            break
        if not started:
            if not (match or bank):
                continue
            started=True
        if previous and row['bbox'][1]-previous['bbox'][3]>max(80,4*(previous['bbox'][3]-previous['bbox'][1])):
            break
        if not bank:
            # A new legal party heading invalidates the financial subsection.
            for m in party_names.LEGAL.finditer(text):
                ident=party_names.exact_identity(m[0])
                if not ident or tuple(ident) not in allowed:
                    return {}
        if match:
            key,m=match
            add(key,m[1],[row],75)
        elif bank:
            group=[row];value=text
            # Explicit wrapped city suffix, rather than arbitrary following text.
            if re.search(r'\bг\.?$',text,re.I) and i+1<len(rows):
                nxt=rows[i+1];tail=lr.compact(nxt['text'])
                if re.fullmatch(r'[А-ЯЁа-яё-]{3,50}',tail) and nxt['bbox'][1]-row['bbox'][3]<=max(20,2*(row['bbox'][3]-row['bbox'][1])):
                    group.append(nxt);value+=' '+tail
            add('Банк',value,group)
        previous=row
    return {k:v for k,v in found.items() if k not in disputed}


def prove_both(parsed,parties):
    """Each side must pass bilateral legal proof; bank data adds an independent gate."""
    result={}
    for party in parties:
        role=party['role']
        legal,_=lr.prove_gate(parsed,parties,role)
        if not legal:
            continue
        fields=dict(legal['fields'])
        side=legal['headingProofs'][role]['side']
        passes=parsed['columns'][side]['passes']
        a,b=lr.heading(passes['6'],parties),lr.heading(passes['4'],parties)
        x,y=bank_rows(a[2],parties,role),bank_rows(b[2],parties,role)
        banks={k:{'value':v['value'],'bbox':v['bbox'],'side':side}
               for k,v in x.items() if k in y and v['value']==y[k]['value'] and lr.same_area(v['bbox'],y[k]['bbox'])}
        bik=banks.get('БИК',{}).get('value','')
        valid_bik=bool(re.fullmatch(r'04\d{7}',bik))
        for key in ('Расчётный счёт','Корреспондентский счёт'):
            if key in banks and (not valid_bik or not account_valid(bik,banks[key]['value'],key=='Корреспондентский счёт')):
                banks.pop(key)
        # BIK requires one independently checksum-validated account in this
        # subsection, not just a nine-digit sequence coincidentally labelled BIK.
        if not valid_bik or not any(k in banks for k in ('Расчётный счёт','Корреспондентский счёт')):
            banks.pop('БИК',None);banks.pop('Банк',None)
        fields.update(banks)
        result[role]=fields
    return result


def party_for(block,parties,placeholder=False):
    """Project role and formal contract role are not aliases; legal identity is."""
    if placeholder:
        hits=[p for p in parties if p['role']==block['kind']]
    else:
        exact=party_names.exact_identity(block['name'])
        # A plain exact display alias is allowed, but no fuzzy or substring
        # match and no inference from a different contractual role.
        plain=party_names.folded(block['name']) if not party_names.legal_name(block['name']) else ''
        hits=[p for p in parties if (exact and tuple(exact) in lr.aliases(p))
              or (plain and any(alias[1]==plain for alias in lr.aliases(p)))]
    return hits[0] if len(hits)==1 else None


def source_fields(con,p,doc,parties):
    """Read authenticated original once for both parties, re-run raster OCR to verify.

    Neither a file name nor flattened page text supplies the numbers. Cache by
    immutable document revision/digest/page; negative entries expire quickly.
    """
    location=lr.section(doc)
    if not location:
        return {}
    key=(_POLICY,p['id'],doc['id'],doc['revision'],doc['digest'],location['page'],lr.digest(parties))
    with _LOCK:
        hit=_CACHE.get(key)
        if hit and (hit[1] or monotonic()-hit[0]<45):
            _CACHE.move_to_end(key)
            return hit[1]
        if con is None:
            return {}
        from .shared_library import source_bytes
        raw=source_bytes(con,p,doc)
        if sha256(raw).hexdigest()!=doc['digest']:
            return {}
        first=lr.run_worker(raw,location['page'])
        initial=prove_both(first,parties) if first else {}
        if initial:
            second=lr.run_worker(raw,location['page'])
            checked=prove_both(second,parties) if second and second['pageDigest']==first['pageDigest'] else {}
            # A mismatch leaves the affected field blank, even if one OCR run
            # appeared confident. Matching fields remain usable suggestions.
            initial={role:{k:v for k,v in values.items() if checked.get(role,{}).get(k)==v} for role,values in initial.items()}
        result={role:values for role,values in initial.items() if values}
        _CACHE[key]=(monotonic(),result)
        while len(_CACHE)>12:
            _CACHE.popitem(last=False)
        return result
