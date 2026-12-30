"""Central, offline language normalization; safe source identifiers are opaque."""
import re
from functools import lru_cache
from .evidence import norm

# Semantic families, not example questions or document-specific values.
_FAMILIES = {
    "contract": "договор договора договору договоре договором контракт контракта контракту контракте контрактом",
    "subcontract": "субподряд субподряда субподряду субподряде генподряд генподряда генподряду генподряде",
    "price": "цена цены цену цене ценой", "amount": "сумма суммы сумму сумме суммой",
    "cost": "стоимость стоимости стоимостью", "total": "общая общий общее общую общей итоговая итоговый итоговое итоговую итоговой полная полный полную полной предельная предельную",
    "contract_adj": "договорная договорную договорной контрактная контрактную контрактной",
    "question": "какая какой какие какое какую какого какова каков каковы сколько",
    "when": "когда", "who": "кто", "where": "где",
    "say": "скажи скажите подскажи подскажите назови назовите покажи покажите укажи укажите найди найдите сообщи сообщите",
    "term": "срок сроки срока сроку сроке сроков срокам сроками сроках",
    "duration": "продолжительность продолжительности длительность длительности",
    "work": "работ работа работы работу работе работам работами работах",
    "perform": "выполнение выполнения выполнению выполнении выполнить исполнение исполнения исполнению исполнении исполнить",
    "begin": "начало начала началу начале начать начинать начнут начинаются приступать приступить",
    "finish": "окончание окончания окончанию окончании окончить закончить заканчивать завершение завершения завершению завершить завершать закончится",
    "handover": "сдача сдачи сдачу сдаче сдать сдавать",
    "payment": "оплата оплаты оплате оплату платеж платежа платежей платежи платежу платежам оплачивают оплатят заплатят",
    "advance": "аванс аванса авансу авансе предоплата предоплаты предоплате предоплату",
    "guarantee": "гарантия гарантии гарантию гарантией гарантий", "bank": "банковская банковской банковскую банковского банковские банковских",
    "notice": "уведомление уведомления уведомлению уведомить уведомлять сообщение сообщения сообщить",
    "penalty": "неустойка неустойки неустойку штраф штрафа штрафы штрафов пени пеня",
    "validity": "действие действия действию действует действовал",
    "customer": "заказчик заказчика заказчику заказчиком заказчике заказчики заказчиков",
    "contractor": "подрядчик подрядчика подрядчику подрядчиком подрядчике подрядчики подрядчиков",
    "general_contractor": "генподрядчик генподрядчика генподрядчику генподрядчиком",
    "subcontractor": "субподрядчик субподрядчика субподрядчику субподрядчиком",
    "parties": "стороны сторон сторона стороной участники участников", "requisites": "реквизиты реквизитов реквизит реквизита",
    "number": "номер номера номеру номере номеров", "date": "дата даты дату дате дат",
    "tax": "ндс налог налога", "rate": "ставка ставки ставку ставке",
    "certificate": "сертификат сертификата сертификату сертификате сертификаты сертификатов",
    "passport": "паспорт паспорта паспорту паспорте паспортов",
    "protocol": "протокол протокола протоколу протоколе протоколы протоколов",
    "drawing": "чертеж чертежа чертежу чертеже чертежей чертежи",
    "project": "проект проекта проекту проекте проектом", "code": "шифр шифра шифру шифре обозначение обозначения",
    "document": "документ документа документу документе документы документов документация документации документацию",
    "design": "проектная проектной проектную рабочая рабочей рабочую",
    "sheet": "лист листа листу листе листы листов",
    "quantity": "количество количества объем объема объему объеме объемы объемов",
    "material": "материал материала материалу материале материалы материалов",
    "delivery": "доставка доставки доставку доставке поставка поставки поставку поставке",
    "manufacture": "изготовление изготовления изготовлению изготовит изготовить",
    "offer": "коммерческое коммерческого коммерческом коммерческие коммерческих коммерческими предложение предложения предложении предложений",
    "conditions": "условия условий условию условием условиям условие условии",
    "comparison": "сравнить сравни сравните сравнение",
    "actual": "фактически фактический фактическая фактические фактических выполнены выполнено выполненных",
    "acceptance": "приемка приемки приемку приемке",
    "unit": "единица единицы единицу единице диаметр диаметра диаметру диаметром",
    "installation": "монтаж монтажа монтажу монтаже монтировать",
    "demolition": "демонтаж демонтажа демонтажу демонтаже",
    "reinforcement": "армирование армирования армированию армировании арматура арматуры",
    "concrete": "бетон бетона бетону бетоне бетонирование бетонирования",
    "pipe": "труба трубы трубу трубе труб трубопровод трубопровода",
    "slab": "плита плиты плиту плите плит",
    "foundation": "фундамент фундамента фундаменту фундаменте фундаменты фундаментов",
    "equipment": "оборудование оборудования оборудованию оборудовании",
    "position": "позиция позиции позицию позиций",
    "cable": "кабель кабеля кабелю кабеле кабели кабелей",
    "draft_create": "составь составьте подготовь подготовьте создай создайте оформи оформите сделай сделайте напиши напишите сформируй сформируйте",
    "letter": "письмо письма письму письме", "act": "акт акта акту акте акты актов",
    "order": "приказ приказа приказу приказе приказы приказов",
    "spec": "спецификация спецификации спецификацию спецификаций",
    "hidden": "скрытых скрытые скрытой освидетельствования освидетельствование аоср",
}
_WORDS={k:tuple(sorted(set(v.split()))) for k,v in _FAMILIES.items()}
_CLASS={w:k for k,words in _WORDS.items() for w in words}
_PROTECTED=set("""договоры договоров договорами договорах договорам контрактов контрактами контракты контрактах контрактам
по в на из к от с со без за до после под при о об над для между и или а но не ни то этот эта это
того этому тем данному данная данного настоящему настоящего этому этой нашем нашей наш наша наше
все весь всех каждого каждой каждый одна один одну двумя два две почему чтобы
ли мне нам вам я мы ты вы он она его их куда как чем же таким таким-то
оплати оплатите удали удалите отправь отправьте подпиши подпишите утверди утвердите опубликуй разошли выгрузи аннулируй отмени исправь убери
пауза продолжи приостанови возобнови составление составлен составлена составить подготовить создать оформить сделать написать сформировать подписан подписали
заключен заключена заключено заключили заключения подписания подписывается согласование
прошу пожалуйста ну нет тогда именно надо нужно необходимо будет были был есть уже еще
составляет стоил стоит итог итого всего полностью целиком прочитай открыть скачай скачайте
поставщик поставщика поставщику покупатель покупателя продавец продавца исполнитель исполнителя
результат обязательство обязательства оплатить оплачено оплачены заплатить платежные рабочие рабочих рабочий календарные календарных календарный
необходимый нужный другой другом второму первый первая последний прошлый будущий текущий
комплект реестр архив пакет форма бланк шаблон журнал смета сметы смету договорной договорное
подряда поставки оказания услуг строительство строительства монтаж монтажа армирование плиты бетона
процент проценты процентов рубль рублей рублях тенге год года месяц месяцев день дней неделя недель
настоящий данные окончательный дополнительное дополнительный дополнительной соглашение соглашения дополнительного доп
либо включая учтено учтен входит включен учтены учтена налоговый налоговая
долларов евро итог количество количество-то оплатах счет счета счету страховка страховой
""".split())
_CYR=re.compile(r"(?<![\w./-])[а-яё]+(?![\w./-])",re.I)
_MULTI=re.compile(r'[\r\n;«»"{}<>\\]')
_FORBIDDEN=re.compile(r"\b(?:удал\w*|отправ\w*|разошл\w*|подпиш\w*|утверд\w*|опублику\w*|оплат(?:и|ите)|аннулир\w*|отмен\w*|выгруз\w*)\b")
_QUESTION=re.compile(r"\b(?:како[йеяю]|каков\w*|сколько|когда|где|кто|что|скажи\w*|подскажи\w*|покажи\w*|найди\w*|назови\w*|укажи\w*|сообщи\w*|сравни\w*)\b")

def _distance(a,b):
    """Edit distance with adjacent transposition."""
    old=list(range(len(b)+1)); prior=None
    for i,x in enumerate(a,1):
        new=[i]+[0]*len(b)
        for j,y in enumerate(b,1):
            new[j]=min(old[j]+1,new[j-1]+1,old[j-1]+(x!=y))
            if i>1 and j>1 and x==b[j-2] and a[i-2]==y:
                new[j]=min(new[j],prior[j-2]+1)
        prior,old=old,new
    return old[-1]

@lru_cache(maxsize=4096)
def _spell(word, previous=""):
    if word in _CLASS or word in _PROTECTED or len(word)<3 or len(word)>24:
        return word
    limit=2 if len(word)>=8 else 1
    best=limit+1; hits=[]
    for family,words in _WORDS.items():
        for form in words:
            if abs(len(word)-len(form))>limit:continue
            if len(word)<=4 and word[0]!=form[0] and word[1:]!=form:continue
            dist=_distance(word,form)
            if dist<best:best,hits=dist,[(family,form)]
            elif dist==best:hits.append((family,form))
    if best>limit:return word
    if len({family for family,_ in hits})!=1:
        # Following a time noun, a verb/status token must not win against
        # the grammatical nominal subject of the deadline.
        nominal=[form for family,form in hits if family=="perform" and form.endswith(("ения","ению","ении"))]
        if previous in _WORDS["term"] and len(nominal)==1:
            return nominal[0]
        return word
    family=hits[0][0]
    forms={form for _,form in hits}
    # Case governance, not a guess at a different domain entity.
    if previous in {"по","к"}:
        dative={"contract":("договору","контракту"),"subcontract":("субподряду","генподряду"),
                "work":("работам",),"payment":("оплате",),"drawing":("чертежу",),"document":("документу",)}
        for form in dative.get(family,()):
            if form in forms or _distance(word,form)<=limit:return form
    return min(forms,key=lambda w:(abs(len(w)-len(word)),w))

def spell_query(query, entities=()):
    if len(query)>230 or _MULTI.search(query) or len(query.split())>20:return query
    # Guard exact document identifiers, quantities, file names and named entities.
    spans=[(m.start(),m.end()) for m in re.finditer(
        r"№\s*[\w./-]+|(?<!\w)номер\s+(?=\S*\d)[\w./-]+|(?<!\w)\S*\d\S*|(?<!\w)\S+\.(?:pdf|docx?|xlsx?|dwg|txt)\b",query,re.I)]
    for value in entities:
        if isinstance(value,str) and len(value)>=3:
            spans.extend((m.start(),m.end()) for m in re.finditer(r"(?<!\w)"+re.escape(value.casefold())+r"(?!\w)",query.casefold()))
    changes=[]; previous=""
    for m in re.finditer(r"(?<![\w./-])([а-яё]{2,})-([а-яё]{2,})(?![\w./-])",query):
        if any(m.start()<end and m.end()>start for start,end in spans):continue
        joined=norm(m[1]+m[2])
        corrected=_spell(joined)
        if corrected in _CLASS:
            changes.append((m.start(),m.end(),corrected))
    for m in _CYR.finditer(query):
        original=m[0]; word=norm(original)
        if any(m.start()<end and m.end()>start for start,end in spans) or (
            original[0].isupper() and m.start()>0 and not original.isupper()):
            previous=word;continue
        corrected=_spell(word,previous)
        if corrected!=word:
            changes.append((m.start(),m.end(),corrected.capitalize() if original[0].isupper() else corrected))
        previous=word
    if len(changes)>3:return query
    for start,end,replacement in sorted(changes,reverse=True):query=query[:start]+replacement+query[end:]
    return query

# Order-independent typed total. Do not discard unknown qualifiers.
_TOTAL_EXTRAS=set("по в за на из а и ну скажи скажите подскажи подскажите покажи покажите назови назовите укажи укажите какая какой какова каков какую сколько общая общий общую общей итог итоговая итоговую полная полную полной предельная предельную стоимость стоимости цена цены цену сумма суммы сумму всего весь целиком составляет составила стоит ли заключен заключили подписан договорная договорную договорной контрактная контрактную контрактной этого данного настоящего наш нашего нашему этому текущего пожалуйста".split())
_SUBTYPE={"субподряда":"субподряда","субподряд":"субподряда","генподряда":"генподряда","генподряд":"генподряда","подряда":"подряда","поставки":"поставки"}
def total_paraphrase(query, entities=()):
    if _MULTI.search(query) or len(query)>180:return None
    q=norm(query).strip(" ?.! ,")
    match=re.search(r"(?:№\s*|(?<!\w)номер\s+(?=\S*\d))([\w./—–-]+)(?=\s|$)",q)
    ident=""
    if match:
        raw=re.search(r"(?:№\s*|(?<!\w)номер\s+(?=\S*\d))([\w./—–-]+)",query,re.I)
        if not raw:return None
        ident=" № "+raw[1]
        q=q[:match.start()]+q[match.end():]
    if re.search(r"[^а-яa-z\s,]",q):return None
    words=q.replace(","," ").split()
    if not words or len(words)>15:return None
    classes=[_CLASS.get(w) for w in words]
    if not (any(c in {"price","amount","cost"} for c in classes) or "стоит" in words):return None
    if not ("contract" in classes or "contract_adj" in classes):return None
    subtype=[_SUBTYPE[w] for w in words if w in _SUBTYPE]
    if len(set(subtype))>1:return None
    allowed=_TOTAL_EXTRAS|set(_SUBTYPE)|set(_WORDS["contract"])|set(_WORDS["contract_adj"])
    if not all(w in allowed for w in words):return None
    for name in entities:
        if isinstance(name,str) and len(name)>3 and re.search(r"(?<!\w)"+re.escape(norm(name))+r"(?!\w)",q) and norm(name) not in allowed:return None
    kind="контракту" if any(w.startswith("контракт") for w in words) else "договору"
    return "Какая общая цена по "+kind+(" "+subtype[0] if subtype else "")+ident+"?"

def normalize_draft_prefix(query):
    """Correct the action and deliverable only; keep requested content exact.

    Draft wording may be a verbatim instruction to include in a Word file.
    A near dictionary match is not permission to rewrite that instruction.
    """
    tokens=list(_CYR.finditer(query))
    if len(tokens)<2:return None
    start=1 if norm(tokens[0][0])=="пожалуйста" else 0
    if start+1>=len(tokens):return None
    verb=norm(tokens[start][0])
    resolved=_spell(verb)
    if resolved not in _WORDS["draft_create"]:return None
    noun=norm(tokens[start+1][0])
    resolved_noun=_spell(noun)
    families={"letter","act","order","spec","hidden","offer"}
    if _CLASS.get(resolved_noun) not in families and noun!="кп":
        return query if verb in _WORDS["draft_create"] else None
    replacements=[]
    def add(m,replacement):
        original=m[0]
        if replacement!=norm(original):
            replacements.append((m.start(),m.end(),replacement.capitalize() if original[0].isupper() else replacement))
    add(tokens[start],resolved)
    add(tokens[start+1],resolved_noun)
    # A recipient immediately after the deliverable is routing metadata;
    # anything after that is the requested letter/act subject, not ours.
    j=start+2
    if j<len(tokens) and norm(tokens[j][0]) in {"на","для"}:j+=1
    if j<len(tokens):
        role=_spell(norm(tokens[j][0]))
        if _CLASS.get(role) in {"customer","contractor","general_contractor","subcontractor"}:
            add(tokens[j],role)
    for a,b,replacement in sorted(replacements,reverse=True):query=query[:a]+replacement+query[b:]
    return query


def normalized_query(query, entities=()):
    """Only repair a verified question/explicit draft family; no action inference."""
    if _MULTI.search(query) or _FORBIDDEN.search(norm(query)) or len(query)>230:return query
    first=norm(query).split()[0].strip(",.!?") if query.split() else ""
    if any(_distance(first,verb)<=1 for verb in ("удали","отправь","подпиши","утверди","оплати","опубликуй","разошли")):
        return query
    from . import contract_clause, contract_terms, context_tax, conversation, matching, workflow
    from . import completion_cost, supplier_quote, passport_visual, drawing_cover, technical_pages
    # Never spell-correct the body of an authored draft. A correction is
    # allowed solely in a recognizable explicit creation prefix.
    draft=normalize_draft_prefix(query)
    if draft is not None:return draft
    if matching.delivery_tail(query):return query
    # Already exact, narrowly parsed fact/continuation: preserve it.
    if (contract_clause.total_requested(query) or contract_clause.information_requested(query)
            or context_tax.requested(query) or contract_terms.followup_request(query)
            or contract_terms.fragment_request(query) or conversation.continuation(query)):
        return query
    candidate=spell_query(query,entities)
    if re.search(r"\b(?:не|нельзя)\b",norm(candidate)) and matching.creation(candidate):return query
    if workflow.classify(candidate)=="restricted":return query
    if contract_clause.total_requested(candidate):return candidate
    total=total_paraphrase(candidate,entities)
    if total and not matching.creation(candidate):return total
    # Russian routinely places the interrogative after the subject. Move
    # only that single token when the resulting complete question is parsed.
    m=re.fullmatch(r"(.+?)\s+(какой|какая|какое|какие|каков|какова|сколько|когда|где|кто)\s*[?.!]*",candidate,re.I)
    if m:
        reordered=m[2]+" "+m[1]+"?"
        if (contract_clause.information_requested(reordered) or contract_terms.request(reordered)
                or drawing_cover.requested(reordered) or passport_visual.requested(reordered)
                or completion_cost.gate(reordered) or supplier_quote.gate(reordered)):
            return reordered
    if candidate==query:return query
    if matching.creation(candidate):return query
    if (contract_clause.information_requested(candidate) or contract_terms.request(candidate)
            or contract_terms.followup_request(candidate) or contract_terms.fragment_request(candidate)
            or context_tax.requested(candidate) or conversation.continuation(candidate) or conversation.contract_fact_subject(candidate)
            or completion_cost.gate(candidate) or supplier_quote.gate(candidate)
            or passport_visual.requested(candidate) or drawing_cover.requested(candidate)
            or technical_pages.may_request(candidate)):
        return candidate
    if _QUESTION.search(norm(candidate)) and workflow.classify(candidate) in {None,"search","cost","advance"}:
        return candidate
    return query

