"""Project-local confirmed participant register (not a document attachment or grant)."""
import re
from hashlib import sha256
from pydantic import BaseModel, Field
from .projects import require, uid
from .party_names import equal_identity

COMPANY = ('Наименование', 'ИНН', 'КПП', 'ОГРН', 'Юридический адрес', 'Генеральный директор',
           'Банк', 'БИК', 'Расчётный счёт', 'Корреспондентский счёт', 'Телефон', 'Электронная почта')
SITE = ('Наименование', 'Адрес', 'Описание')
DEPARTMENT = ('Наименование', 'Руководитель', 'Описание')
DEPARTMENTS = {'pto': {'aosr', 'act'}, 'supply': {'offer'}}


class Confirmation(BaseModel):
    values: dict[str, str] = Field(max_length=20)
    expectedRevision: str = Field(default='', max_length=64)


def schema(b):
    return COMPANY if b['type'] == 'organization' else DEPARTMENT if b['type'] in ('pto','supply','knowledge') else SITE


def binding(b):
    return [b['type'], b['kind'], b['name']]


def current(p, b):
    record = p.get('blockRegister', {}).get(b['id'], {})
    return record if record.get('binding') == binding(b) else {}


def revision(p,b):
    return current(p,b).get('revision') or sha256('\0'.join(binding(b)).encode()).hexdigest()


def suggestions(p, b, con=None):
    """Exact original identity and spatially proven contract fields, still provisional."""
    from .evidence import current_document, records, norm, ref
    from . import mapped_participants, draft_visible_word, source_scope
    placeholder = b['type']=='organization' and norm(b['name']) in {norm(b['kind']), 'организация'}
    def matches(value):
        return placeholder or equal_identity(value,b['name'])
    results = {k: [] for k in schema(b)}
    replaced = {d.get('replaces') for d in p['docs']}
    for doc in p['docs']:
        if (not source_scope.eligible(p,doc) or doc.get('shared') or doc.get('demoSource') or doc['id'] in replaced
                or doc['status'] not in ('review', 'confirmed') or not current_document(p['id'], doc)
                or doc['scope'] not in ('organization','project') or doc['kind'] not in ('card','contract','subcontract')):
            continue
        if b['type']=='organization' and doc['kind']=='card' and not doc.get('ocr'):
            proof = mapped_participants._card_proof(doc)
            if proof and (not placeholder or proof['role']==b['kind']) and any(matches(value) for value in (proof['short'], proof['full']) if value) and (not proof['role'] or proof['role']==b['kind']):
                exact = next((item for item in proof['pairs'] if matches(item['value'])),None)
                if exact:
                    results['Наименование'].append({**ref(doc,exact['ref']),'value':exact['value']})
                labels = {label.casefold().replace('ё','е'):label for label in COMPANY[1:]}
                labels.update({'р/с':'Расчётный счёт','к/с':'Корреспондентский счёт','e-mail':'Электронная почта','email':'Электронная почта','тел.':'Телефон','директор':'Генеральный директор'})
                for line in doc['lines']:
                    pair=re.fullmatch(r'\s*([^:\n]{1,80}?)\s*:\s*(\S.{0,499})',line['text'])
                    if not pair:
                        continue
                    label=labels.get(pair[1].strip().casefold().replace('ё','е'))
                    value=pair[2].strip()
                    if not label or '\t' in value or not value.isprintable():
                        continue
                    if doc['name'].lower().endswith('.docx') and doc.get('provisional_visibility',{}).get('lines',{}).get(line['ref'])!=draft_visible_word.proof_digest(line['text']):
                        continue
                    results[label].append({**ref(doc,line['ref']),'value':value})
        if b['type']=='organization' and doc['kind'] in ('contract','subcontract'):
            if doc.get('ocr'):
                from .letter_addressee import pdf_preamble
                from . import register_requisites
                from fastapi import HTTPException
                proof = pdf_preamble(doc)
                parties=(proof or {}).get('parties',[])
                party=register_requisites.party_for(b,parties,placeholder)
                if party:
                    try:
                        spatial=register_requisites.source_fields(con,p,doc,parties).get(party['role'],{}) if doc['scope']=='project' else {}
                    except HTTPException:
                        spatial={}
                    if spatial or not party.get('lowConfidence'):
                        # Keep an existing exact alias in its project card. The
                        # formal contractual role is provenance, not a role edit.
                        val=party.get('company',party['displayCompany']) if placeholder else b['name']
                        results['Наименование'].append({**ref(doc,' · '.join(party['refs'])),'value':val})
                    location=register_requisites.lr.section(doc)
                    if spatial and location:
                        address=next((key for key in ('Юридический адрес','Место нахождения') if key in spatial),None)
                        for key,v in spatial.items():
                            label='Юридический адрес' if key==address else key
                            if label not in results or (key!='Юридический адрес' and key in ('Место нахождения','Адрес из реквизитов договора') and key!=address):
                                continue
                            source=f"Стр. {location['page']} · {party['role']} по договору"
                            results[label].append({**ref(doc,source),'value':v['value'],'formalRole':party['role'],
                                                   'spatialProof':True,'page':location['page'],'side':v['side']})
            else:
                pairs=mapped_participants._native_pairs(doc,{b['kind']} if placeholder else set(mapped_participants.ROLES) if hasattr(mapped_participants,'ROLES') else {'Заказчик','Подрядчик','Генподрядчик','Субподрядчик','Застройщик','Проектировщик','Технический заказчик','Поставщик'}) or []
                for f in pairs:
                    if matches(f['value']):
                        results['Наименование'].append({**ref(doc,f['ref']),'value':f['value']})
        if doc.get('ocr') or doc['status'] != 'confirmed':
            continue
        for row in records(doc):
            if not row.valid():
                continue
            def originals(key):
                return [f for f in row.get(key) if f['original'] and f.get('confidence') == 'text']
            if b['type'] == 'organization':
                names = originals(b['kind'])
                # A card can supply our own entity using the legal identity, but never a different party.
                if doc['kind'] == 'card' and b['id'] == p.get('own') and doc['scope'] == 'organization':
                    names += originals('Генподрядчик')
                names = [f for f in names if matches(f['value'])]
                if not names:
                    continue
                results['Наименование'] += names
                # Contract records regularly contain both parties. Never copy generic requisites/directors there.
                if doc['kind'] != 'card':
                    continue
                roles = ('Генподрядчик','Заказчик','Подрядчик','Субподрядчик','Застройщик','Проектировщик','Поставщик','Технический заказчик','Инвестор','Технадзор')
                if any(not equal_identity(f['value'], b['name']) for role in roles for f in originals(role)):
                    continue
                for f in originals('Реквизиты'):
                    value = f['value']
                    # Typed labels are essential; bare digits under generic «Реквизиты» are not assigned.
                    for label, pattern in {'ИНН': r'ИНН\s*[:№]?\s*(\d{10}|\d{12})(?!\d)',
                                           'КПП': r'КПП\s*[:№]?\s*(\d{9})(?!\d)',
                                           'ОГРН': r'ОГРН\s*[:№]?\s*(\d{13}|\d{15})(?!\d)',
                                           'БИК': r'БИК\s*[:№]?\s*(\d{9})(?!\d)',
                                           'Расчётный счёт': r'(?:р/с|расч[её]тный сч[её]т)\s*[:№]?\s*(\d{20})(?!\d)',
                                           'Корреспондентский счёт': r'(?:к/с|корреспондентский сч[её]т)\s*[:№]?\s*(\d{20})(?!\d)'}.items():
                        for m in re.finditer(pattern,value,re.I):
                            results[label].append({**f,'value':m.group(1)})
                if any(norm(f['value'])=='генеральный директор' for f in originals('Должность')):
                    results['Генеральный директор'] += originals('ФИО')
            elif b['type'] in ('project','object','part','section'):
                results['Наименование'] += [f for f in originals('Объект') if norm(f['value']) == norm(b['name'])]
    if placeholder:
        candidates=results['Наименование']
        if (not candidates or norm(candidates[0]['value']) in {norm(b['kind']), 'организация'}
                or any(not equal_identity(v['value'],candidates[0]['value']) for v in candidates)):
            return {}
        return suggestions(p,{**b,'name':candidates[0]['value']},con)
    return {k: {'value': vals[0]['value'], 'source': vals[0]['name']+' · '+vals[0]['ref'],
                'doc': vals[0]['doc'], 'revision': vals[0]['revision'],
                **{key:vals[0][key] for key in ('formalRole','spatialProof','page','side') if key in vals[0]}}
            for k,vals in results.items() if vals and len({norm(v['value']) for v in vals})==1}


def read(p,b,con=None):
    rec=current(p,b)
    hints=suggestions(p,b,con)
    vals={k: (rec.get('values',{}).get(k) or hints.get(k,{}).get('value',b['name'] if k=='Наименование' else ''))
          if rec.get('rejected',{}).get(k)!=hints.get(k) or not rec else rec.get('values',{}).get(k,'') for k in schema(b)}
    return {'values':vals,'revision':revision(p,b),'suggestions':hints,'confirmed':bool(rec and vals==rec.get('values'))}


def confirm(p,b,body):
    require(body.expectedRevision == revision(p,b), 'Данные блока изменились. Откройте его заново.',409)
    require(set(body.values)==set(schema(b)), 'Неверный состав реквизитов')
    vals={k:v.strip() for k,v in body.values.items()}
    from .evidence import acceptable
    require(all(len(v)<=500 and '\x00' not in v and acceptable(v) for v in vals.values()), 'Допустимо не больше 500 символов без служебных меток')
    require(vals['Наименование'] and len(vals['Наименование'])<=100,'Укажите наименование (до 100 символов)')
    for label,sizes in {'ИНН':(10,12),'КПП':(9,),'ОГРН':(13,15),'БИК':(9,),'Расчётный счёт':(20,), 'Корреспондентский счёт':(20,)}.items():
        val=vals.get(label,'')
        require(not val or (val.isascii() and val.isdigit() and len(val) in sizes),'Проверьте '+label)
    hints=suggestions(p,b)
    sources={k: hints[k] if k in hints and hints[k]['value']==v else {'source':'Подтверждено пользователем'} for k,v in vals.items() if v}
    # Name is a visible, editable block value. Organization binding safeguards are handled by caller.
    b['name']=vals['Наименование']
    p.setdefault('blockRegister',{})[b['id']]={'binding':binding(b),'revision':uid(),'values':vals,'sources':sources,
                                            'rejected':{k:hints[k] for k,v in vals.items() if not v and k in hints}}
    return read(p,b)


def fact(p,b,field,key):
    rec=current(p,b)
    value=rec.get('values',{}).get(field,'')
    if not value:
        return None
    label=f'Утверждённая карточка {b["kind"] or b["type"]} · {b["name"]} · {field}'
    return dict(doc='request',ref=label,kind='request',name=label,version=1,key=key,value=value,
                id=f'block-register-{b["id"]}-{rec["revision"]}-{field}', blockRegister=b['id'], registerRevision=rec['revision'],
                registerSource=rec.get('sources',{}).get(field,{}))


def participant(graph,key):
    if graph.blocked or len(graph.contract_ids)>1:
        return []
    p=graph.p
    roles=[b for b in graph.blocks.values() if b['type']=='organization' and b['kind']==key]
    if key=='Генподрядчик' and graph.company:
        roles=[b for b in roles if b['id']==graph.company]
    if key=='Объект':
        roles=[graph.blocks[graph.site]] if graph.site else [b for b in graph.blocks.values() if b['type']=='project']
    if len(roles)!=1:
        return []
    val=fact(p,roles[0],'Наименование',key)
    return [val] if val else []


def role_block(graph, role):
    blocks=[b for b in graph.blocks.values() if b['type']=='organization' and b['kind']==role]
    return blocks[0] if len(blocks)==1 and not graph.blocked and len(graph.contract_ids)<=1 else None


def hinted_value(graph,hint):
    """Only a role-labelled field can receive legal or bank requisites."""
    roles=hint.get('participantRoles',[])
    b=role_block(graph,roles[0]) if len(roles)==1 else None
    if not b:
        return []
    label=hint.get('label','').casefold().replace('ё','е')
    matched=[]
    for field in COMPANY[1:]:
        folded=field.casefold().replace('ё','е')
        if re.search(r'(?<!\w)'+re.escape(folded)+r'(?!\w)',label):
            matched.append(field)
    for field,pattern in {'Расчётный счёт':r'\bр/с\b|\bрасчетн\w*\s+счет\w*',
                          'Корреспондентский счёт':r'\bк/с\b|\bкорреспондентск\w*\s+счет\w*'}.items():
        if field not in matched and re.search(pattern,label): matched.append(field)
    if matched:
        vals=[(f,fact(graph.p,b,f,hint['canonical'])) for f in matched]
        if len(vals)==1:
            return [vals[0][1]] if vals[0][1] else []
        vals=[(f,v) for f,v in vals if v]
        if vals:
            return [{**vals[0][1],'value':'; '.join(f+': '+v['value'] for f,v in vals)}]
        return []
    if hint['canonical']=='Реквизиты':
        fields=('ИНН','КПП','ОГРН','Юридический адрес','Банк','БИК','Расчётный счёт','Корреспондентский счёт')
        vals=[fact(graph.p,b,f,hint['canonical']) for f in fields]
        vals=[(f,v) for f,v in zip(fields,vals) if v]
        if vals:
            return [{**vals[0][1],'value':'; '.join(f+': '+v['value'] for f,v in vals)}]
    return []


def _combined(p,b,key,fields):
    vals=[(f,fact(p,b,f,key)) for f in fields]
    vals=[(f,v) for f,v in vals if v]
    if not vals:return []
    return [{**vals[0][1],"value":"; ".join(f+": "+v["value"] for f,v in vals),
             "registerSources":{f:v.get("registerSource",{}) for f,v in vals}}]


def direct_value(graph,template,key,kind):
    """Return None for an unrelated slot; [] for a role-labelled blank.

    A qualified field whose register value is absent must never fall
    through to an ordinary company-name field. The signature/authority
    pathway is separate from this printed-requisite lookup.
    """
    if not template or graph.blocked or len(graph.contract_ids)>1:return None
    from .form_fields import participant_roles
    slots=[s for s in template.get("slots",[]) if s.get("key")==key]
    if not slots:return None
    if kind=="correspondence" and key=="Реквизиты организации":
        own=graph.blocks.get(graph.p.get("own"))
        if own and own["type"]=="organization":
            return _combined(graph.p,own,key,("ИНН","КПП","ОГРН","Юридический адрес","Банк","БИК","Расчётный счёт","Корреспондентский счёт","Телефон","Электронная почта"))
        return []
    if len(slots)!=1:return None
    slot=slots[0]
    label=" ".join(str(slot.get(k) or "") for k in ("label","raw"))
    # A native placeholder often contains only a canonical key; the role is
    # printed next to it in the same physical paragraph. Do not borrow nearby
    # labels from other cells or from a paragraph with multiple placeholders.
    same_ref=[s for s in template.get("slots",[]) if slot.get("ref") and s.get("ref")==slot["ref"]]
    if len(same_ref)==1 and slot.get("raw"):
        line=next((r.get("text","") for r in template.get("lines",[]) if r.get("ref")==slot["ref"]),"")
        if line.count(slot["raw"])==1:
            prefix=line.split(slot["raw"],1)[0]
            if len(prefix)<=120:label=prefix+" "+label
    roles=participant_roles(label)
    qualifier=re.search(r"\b(?:директор\w*|представител\w*|адрес\w*|банк\w*|реквизит\w*|инн|кпп|огрн|бик|счет\w*|счёт\w*)\b|\b[рк]/с\b",label,re.I)
    if qualifier:
        if len(roles)!=1:return []
        b=role_block(graph,roles[0])
        if not b:return []
        entry=hinted_value(graph,{"label":label,"participantRoles":roles,"canonical":key})
        if entry or current(graph.p,b):
            # An explicitly confirmed register, including a deliberate empty
            # field, is authoritative for this role.
            return entry
        # Preserve previously verified, role-labelled document requisites
        # while the participant register has not yet been confirmed. Generic
        # company names, bank values for other parties, and unlabeled values
        # cannot enter this field.
        if key=="Реквизиты" and re.search(r"\bреквизит\w*\b",label,re.I):
            candidates=[]
            docs={d["id"]:d for d in graph.docs}
            for value in graph._document_participants(key):
                doc=docs.get(value.get("doc"),{})
                if not value.get("original") or value.get("effective")!="confirmed":continue
                line=next((r["text"] for r in doc.get("lines",[]) if r["ref"]==value.get("ref")),"")
                pair=re.fullmatch(r"(.{1,80}?)\s*[:=|]\s*(.+)",line)
                if (pair and participant_roles(pair[1])==roles and re.search(r"\bреквизит\w*\b",pair[1],re.I)
                    and pair[2].strip()==value.get("value")):
                    candidates.append(value)
            return candidates
        return []
    return participant(graph,key) or None


def department(order):
    query=order.get('query','').casefold().replace('ё','е')
    if order['type']=='offer' or re.search(r'\b(?:накладн\w*|товарно-транспортн\w*|коммерческ\w+ предложен\w+|спецификац\w+)\b',query):
        return 'supply'
    if order['type'] in ('act','aosr') or re.search(r'\b(?:аоср|акт(?:а|ы|ов|у|ом|е|ами|ах)?|исполнительн\w+ (?:схем\w*|документац\w*))\b',query):
        return 'pto'
    return ''


def destination(p,order):
    dep=department(order)
    if not dep:
        return ''
    matches=[b['id'] for b in p['blocks'] if b['type']==dep]
    if order.get('block') in matches:
        return order['block']
    return matches[0] if len(matches)==1 else ''


def assign_archive(p,order):
    """Capture unique/explicit routing when output is actually generated."""
    if order.get('archiveBlock'):
        return
    key=destination(p,order)
    if key:
        order['archiveBlock']=key


def archive(p,b):
    if b['type'] not in DEPARTMENTS:
        return []
    return [d for d in p['drafts'] if (d.get('archiveBlock') or destination(p,d))==b['id'] and d.get('artifact',{}).get('sha256') and not d.get('blocked')]
