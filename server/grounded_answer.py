"""Topic-independent local answer composition from an authorized literal catalogue.

The caller owns retrieval, ACL, scope, visible-source proof and revision checks.
This module never queries storage, changes project state, invokes tools, or calls
an external provider. A model chooses complete evidence units plus a readable
answer layout; code fills exact source text. Arbitrary paraphrasing is not
accepted: checking only the numbers/word overlap cannot prove entailment.
"""
import json
import re
import unicodedata
from dataclasses import dataclass

from . import knowledge, local_intent, matching
from .model_json import loads as strict_json

METHOD = "Локальная модель · ответ на основании точных фрагментов документов"
MAX_SEGMENTS = 6
MAX_TEXT = 1000
MAX_TOTAL = 2050
MAX_SELECTED = 4
MAX_PROMPT = 2800
MAX_ANSWER_TEMPLATE = 280
RECEIPT = re.compile(r"\[e([1-9][0-9]*)\]")
# Keep unnecessary contacts and identifiers away from model prompt. Avoid
# treating every eight-digit construction quantity or price as a phone.
PRIVATE = re.compile(
    r"\S+@\S+|(?<!\w)\+\d(?:[\d ()-]*\d){9,13}(?!\w)|"
    r"\b(?:телефон\w*|тел\.|моб\.|снилс|паспорт\s+гражданина|"
    r"инн|огрн|бик|расч[её]тн\w*\s+сч[её]т|лицев\w*\s+сч[её]т|фио|"
    r"контакт\w*|реквизит\w*)\s*[:№=]|"
    r"\b[А-ЯЁ]\.\s*[А-ЯЁ]\.\s*[А-ЯЁ][а-яё]+|"
    r"\b[А-ЯЁ][а-яё]+\s+[А-ЯЁ]\.\s*[А-ЯЁ]\.\b",
    re.I,
)
MUTATION = re.compile(
    r"\b(?:удали|удалите|отправь|отправьте|подпиши|подпишите|утверди|утвердите|"
    r"оплати|оплатите|внеси|внесите|исправь|исправьте|измени|измените|"
    r"сохрани|сохраните|выгрузи|выгрузите|скачай|скачайте|"
    r"отмени|отмените|создай|создайте|составь|составьте|сформируй|сформируйте)\b",re.I
)
# Surrounding prose has no fact-bearing terms: no negation, amount, party,
# causal inference, dates, obligation, direction or yes/no judgment.
NEUTRAL = (
    "по найденным сведениям", "по найденному фрагменту", "в найденном фрагменте",
    "по документу", "по документам", "согласно документу", "согласно документам",
    "в документе указано", "в документах указано", "найдено в документе",
    "найдено в документах", "из документа", "из документов", "в частности",
    "также", "кроме того", "дополнительно", "кратко", "ответ",
    "сведения из документа", "сведения из документов", "найденные сведения",
)
GLUE = re.compile(r"(?:"+"|".join(re.escape(x) for x in sorted(NEUTRAL,key=len,reverse=True))+r")",re.I)
PUNCTUATION = re.compile(r"^[\s:;,.«»\"'„“”()—–…•-]*$")


@dataclass(frozen=True)
class Segment:
    """Immutable snapshot. Internal source metadata never enters the prompt."""
    text: str
    source_json: str

    @property
    def sources(self):
        return json.loads(self.source_json)


def _clean(text):
    return (isinstance(text,str) and 1 <= len(text) <= MAX_TEXT and text.strip()
            and "{{" not in text and not PRIVATE.search(text)
            and not any(unicodedata.category(c) in {"Cc","Cf"} and c not in "\n\r\t" for c in text))


def _heading_only(text, source):
    if source.get("heading") or source.get("isHeading"):
        return True
    stripped=re.sub(r"^(?:#+\s*|\d+(?:\.\d+)*[.)]?\s+)","",text.strip())
    letters=[c for c in stripped if c.isalpha()]
    return (text.rstrip().endswith(":") or not letters
            or bool(len(letters)>=4 and all(c.isupper() for c in letters)
                    and len(stripped.split())>=2 and len(stripped)<140))


def _source_ok(source):
    return (isinstance(source,dict) and isinstance(source.get("text"),str)
            and all(isinstance(source.get(k),str) and source[k] for k in ("doc","revision","ref"))
            and isinstance(source.get("version"),int) and not isinstance(source["version"],bool)
            and source.get("sourceStatus","confirmed") in {"confirmed","review"}
            and source.get("key") not in knowledge.PRIVATE_FIELDS
            and _clean(source["text"]))


def prepare(hits):
    """Freeze complete, caller-verified passage units; never truncate a clause.

    A hit is {"text": exact joined rows, "sources": [standard source dicts]}
    or a single standard source dict with text. Each group stays intact:
    selecting its handle necessarily returns all rows and all references.
    """
    result=[]; seen=set(); total=0
    for hit in hits:
        if not isinstance(hit,dict):
            continue
        text=hit.get("text")
        sources=hit.get("sources",[hit])
        if not _clean(text) or not isinstance(sources,(list,tuple)) or not 1<=len(sources)<=12:
            continue
        if not all(_source_ok(s) for s in sources):
            continue
        if text!="\n".join(s["text"] for s in sources):
            continue
        if len(sources)==1 and _heading_only(text,sources[0]):
            continue
        # A passage cannot combine rows from different revisions or sources.
        if len({(s["doc"],s["revision"],s["version"]) for s in sources})!=1:
            continue
        if len({(s["ref"],s["text"]) for s in sources})!=len(sources):
            continue
        try:
            frozen=json.dumps(list(sources),ensure_ascii=False,sort_keys=True,separators=(",",":"),allow_nan=False)
        except (TypeError,ValueError):
            continue
        if frozen in seen or total+len(text)>MAX_TOTAL:
            continue
        result.append(Segment(text,frozen));seen.add(frozen);total+=len(text)
        if len(result)==MAX_SEGMENTS:
            break
    return tuple(result)


def eligible(query):
    return (isinstance(query,str) and 1<=len(query.strip())<=600
            and not MUTATION.search(query) and not matching.creation(query))


def schema(segments):
    handles=["e"+str(i) for i in range(1,len(segments)+1)]
    return {
        "type":"object","properties":{
            "status":{"type":"string","enum":["answer","unclear"]},
            "evidence":{"type":"array","maxItems":MAX_SELECTED,
                        "items":{"type":"string","enum":handles}},
            "answer":{"type":"string","maxLength":MAX_ANSWER_TEMPLATE},
        },
        "required":["status","evidence","answer"],"additionalProperties":False,
    }


def prompt(query,segments,context=""):
    if not eligible(query) or not segments or len(segments)>MAX_SEGMENTS:
        return ""
    context=knowledge.mask(context[:400]) if isinstance(context,str) else ""
    question=knowledge.mask(query)
    value={
        "question":question,
        "context":context,
        "passages":[{"id":"e"+str(i),"type":s.sources[0].get("kind","other"),
                     "base":s.sources[0].get("scope",""),"text":s.text} for i,s in enumerate(segments,1)],
    }
    data=json.dumps(value,ensure_ascii=False,separators=(",",":"))
    return data if len(data)<=MAX_PROMPT else ""


def _neutral(text):
    # The non-source part is a small closed grammar of neutral introductions
    # and punctuation only. Reject every new number, entity, qualifier or verb.
    return bool(PUNCTUATION.fullmatch(GLUE.sub("",text)))


def validate(segments,raw):
    """Return exact source-bound content or None. Never execute model output."""
    if not segments or len(segments)>MAX_SEGMENTS or not isinstance(raw,str) or len(raw)>4096:
        return None
    try:
        value=strict_json(raw.strip().removesuffix("[end of text]").strip())
    except (ValueError,TypeError,RecursionError):
        return None
    if not isinstance(value,dict) or set(value)!={"status","evidence","answer"}:
        return None
    status,evidence,answer=value["status"],value["evidence"],value["answer"]
    if status not in ("answer","unclear") or not isinstance(evidence,list) or not 1<=len(evidence)<=MAX_SELECTED:
        return None
    if not all(isinstance(e,str) and re.fullmatch(r"e[1-9][0-9]*",e) for e in evidence):
        return None
    if len(set(evidence))!=len(evidence) or any(int(e[1:])>len(segments) for e in evidence):
        return None
    if not isinstance(answer,str) or not answer.strip() or len(answer)>MAX_ANSWER_TEMPLATE:
        return None
    handles=["e"+m.group(1) for m in RECEIPT.finditer(answer)]
    if handles!=evidence or not _neutral(RECEIPT.sub("",answer)):
        return None
    chosen={e:segments[int(e[1:])-1] for e in evidence}
    # Never trust a caller-created or altered Segment if its source rows no
    # longer reproduce its text, metadata or grouped identity.
    try:
        if tuple(prepare({"text":s.text,"sources":s.sources} for s in chosen.values()))!=tuple(chosen.values()):
            return None
    except (ValueError,TypeError,AttributeError):
        return None
    rendered=RECEIPT.sub(lambda m: chosen["e"+m.group(1)].text,answer).strip()
    sources=[]; seen=set()
    for e in evidence:
        for source in chosen[e].sources:
            key=(source["doc"],source["revision"],source["ref"],source["text"])
            if key not in seen:
                seen.add(key);sources.append(source)
    provisional=any(s.get("provisional") or s.get("sourceStatus")=="review"
                    or s.get("confidence")=="low" or s.get("partialRead")
                    or s.get("unresolvedPrice") for s in sources)
    unclear=status=="unclear" or provisional
    if status=="unclear":
        rendered="Однозначный ответ не подтверждён. Найдены следующие сведения:\n"+rendered
    if provisional:
        rendered+="\nПо автоматически прочитанному или неполному тексту; сверьте оригинал."
    return dict(answer=rendered,sources=sources,kind="clarify" if unclear else "answer",method=METHOD)


def propose(query,segments,context=""):
    """Only bounded local LLM. None means use the normal core fallback."""
    data=prompt(query,segments,context)
    if not data or not local_intent.available():
        return None
    left=local_intent.remaining()
    if left is not None and left<12:
        return None
    try:
        raw=local_intent.complete(data,schema(segments),"grounded_answer")
    except (OSError,ValueError,TimeoutError,TypeError):
        return None
    result=validate(segments,raw)
    if result:
        result["model"]=local_intent.executed_model_name()
    return result
