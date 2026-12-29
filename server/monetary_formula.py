"""Small interpreter for an authored visible monetary total, not an Excel engine.

No eval, external names, links, worksheets, arbitrary functions, cached-only
values or cross-column-category dependencies. Every dependency remains inside
the caller's already recognized physical amount column group.
"""
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
import re

from openpyxl.utils.cell import coordinate_to_tuple

_TOKEN = re.compile(r"\s*(\$?[A-Z]{1,3}\$?\d{1,5}|\d{1,13}(?:\.\d{1,8})?|SUM|ROUND|[()+*/,:%-])", re.I)
_CELL = re.compile(r"\$?[A-Z]{1,3}\$?\d{1,5}", re.I)
_NUMBER = re.compile(r"[+-]?(?:\d{1,13}|\d{1,3}(?: \d{3}){1,4})(?:[.,]\d{1,8})?")
MAX_CELLS, MAX_DEPTH, MAX_RANGE, MAX_TOKENS = 160, 12, 100, 80


def bounded(value):
    if not value.is_finite() or abs(value)>Decimal("1000000000000"):
        raise ValueError("monetary magnitude")
    return value


def literal(value):
    if isinstance(value,bool) or value is None:
        raise ValueError("not literal")
    raw=str(value).strip().replace("\u00a0"," ").replace("\u202f"," ")
    if not _NUMBER.fullmatch(raw):
        raise ValueError("not literal money")
    return bounded(Decimal(raw.replace(" ","").replace(",",".")))


def tokens(formula):
    if not isinstance(formula,str) or not formula.startswith("=") or len(formula)>220:
        raise ValueError("formula shape")
    tail=formula[1:].strip()
    out=[]
    while tail:
        m=_TOKEN.match(tail)
        if not m or len(out)>=MAX_TOKENS:
            raise ValueError("unsupported formula")
        out.append(m[1].upper()); tail=tail[m.end():]
    return out


class Evaluator:
    def __init__(self, cells, formulas, permitted, merged_blank, cache=None):
        self.cells=cells
        self.formulas=formulas
        self.permitted=permitted
        self.merged_blank=merged_blank
        self.cache=cache or {}
        self.used=set()
        self.stack=set()
        self.memo={}

    def cell(self, address):
        if not self.permitted(address):
            raise ValueError("external or hidden monetary cell")
        if address in self.memo:
            return self.memo[address]
        if address in self.stack or len(self.stack)>=MAX_DEPTH or len(self.used)>=MAX_CELLS:
            raise ValueError("formula dependency bound/cycle")
        self.used.add(address); self.stack.add(address)
        try:
            raw=self.cells.get(address)
            if address in self.formulas:
                value=_Parser(self,tokens(raw)).parse()
                if address in self.cache:
                    try:
                        cached=literal(self.cache[address])
                    except (ValueError,InvalidOperation) as exc:
                        raise ValueError("invalid cached formula") from exc
                    if abs(cached-value)>Decimal("0.000001"):
                        raise ValueError("stale cached formula")
            else:
                value=literal(raw)
            self.memo[address]=bounded(value)
            return self.memo[address]
        finally:
            self.stack.remove(address)

    def range_sum(self, first,last):
        a,b=coordinate_to_tuple(first.replace("$",""))
        c,d=coordinate_to_tuple(last.replace("$",""))
        if c<a or d<b or (c-a+1)*(d-b+1)>MAX_RANGE:
            raise ValueError("formula range bound")
        total=Decimal(0)
        for row in range(a,c+1):
            for col in range(b,d+1):
                address=(row,col)
                if not self.permitted(address):
                    raise ValueError("hidden or unrelated sum dependency")
                if address not in self.cells and self.merged_blank(address):
                    continue  # Excel's physically empty merged continuation.
                total=bounded(total+self.cell(address))
        return total

    def evaluate(self,address):
        with localcontext() as context:
            context.prec=28
            try:
                out=self.cell(address)
            except ArithmeticError as exc:
                raise ValueError("unsupported arithmetic") from exc
        return out, sorted(self.used)


class _Parser:
    def __init__(self, evaluator, values):
        self.e=evaluator; self.v=values; self.n=0; self.depth=0

    def take(self, expected=None):
        if self.n>=len(self.v):
            raise ValueError("short formula")
        value=self.v[self.n]
        if expected is not None and value!=expected:
            raise ValueError("formula syntax")
        self.n+=1
        return value

    def peek(self):
        return self.v[self.n] if self.n<len(self.v) else None

    def parse(self):
        value=self.expr()
        if self.peek() is not None:
            raise ValueError("formula tail")
        return bounded(value)

    def expr(self):
        value=self.term()
        while self.peek() in {"+","-"}:
            op=self.take(); right=self.term()
            value=bounded(value+right if op=="+" else value-right)
        return value

    def term(self):
        value=self.factor()
        while self.peek() in {"*","/"}:
            op=self.take(); right=self.factor()
            value=bounded(value*right if op=="*" else value/right)
        return value

    def factor(self):
        self.depth+=1
        if self.depth>MAX_DEPTH:
            raise ValueError("formula nesting")
        try:
            value=self.take()
            if value in {"+","-"}:
                out=self.factor()
                return out if value=="+" else -out
            if value=="(":
                out=self.expr(); self.take(")")
                return out
            if value=="SUM":
                self.take("("); first=self.take(); self.take(":"); last=self.take(); self.take(")")
                if not _CELL.fullmatch(first) or not _CELL.fullmatch(last):
                    raise ValueError("nonphysical sum")
                return self.e.range_sum(first,last)
            if value=="ROUND":
                self.take("("); out=self.expr(); self.take(","); digits=self.take(); self.take(")")
                if not re.fullmatch(r"[0-4]",digits):
                    raise ValueError("round precision")
                return bounded(out.quantize(Decimal(1).scaleb(-int(digits)), rounding=ROUND_HALF_UP))
            if _CELL.fullmatch(value):
                return self.e.cell(coordinate_to_tuple(value.replace("$","")))
            if not re.fullmatch(r"\d{1,13}(?:\.\d{1,8})?",value):
                raise ValueError("unknown formula symbol")
            out=literal(value)
            if self.peek()=="%":
                self.take("%"); out=out/100
            return out
        finally:
            self.depth-=1