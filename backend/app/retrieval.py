"""Tiny, version-scoped dictionary retrieval. No network or shared mutable index."""
from collections import Counter
import math
import re,json
from pathlib import Path
from functools import lru_cache
from .language import normalize

@lru_cache(maxsize=1)
def encoder():
    return json.loads(Path(__file__).with_name("retail_vectors.json").read_text(encoding="utf8"))

def embed(terms):
    vocab=encoder()["tokens"]
    vectors=[vocab[t] for t in terms if t in vocab]
    # Character features refine known phrases, but cannot alone trigger a match.
    if not vectors:
        return []
    chars=sorted({c for t in terms if not t.isascii() for c in t if c in vocab})
    if len(chars)>=2:
        vectors.extend([[.5*x for x in vocab[c]] for c in chars])
    return [sum(axis) for axis in zip(*vectors)]

def alignment(a,b):
    return sum(x*y for x,y in zip(a,b))/(math.hypot(*a)*math.hypot(*b) or 1)



def tokens(text):
    for term in re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+",text.lower()):
        if term.isascii():
            yield term
        else:
            for n in (2,3):
                for i in range(len(term)-n+1):
                    yield term[i:i+n]


def search(spec,query,limit=3,*,dense=True):
    """Rank matching word sequences with BM25 and cosine similarity of sparse TF-IDF vectors."""
    metrics=spec.get("metrics",[])
    if not metrics or not query.strip():
        return []
    # Score supporting text separately so long articles cannot dilute the glossary.
    support = {}
    for score, hit in ranked_chunks(spec,query,dense=dense):
        support.setdefault(hit["metric"],min(score,2.0))
    docs=[Counter(tokens(" ".join([m["id"],m["label"],*m["aliases"],m["definition"],m.get("note",""),m.get("view_note","")])))
          for m in metrics]
    terms=Counter(tokens(query))
    size=len(docs)
    avg=sum(map(Counter.total,docs))/size or 1
    df=Counter(t for d in docs for t in d)
    idf={t:math.log(1+(size-n+.5)/(n+.5)) for t,n in df.items()}

    def vector(d):
        v={t:(1+math.log(n))*idf[t] for t,n in d.items() if t in idf}
        norm=math.sqrt(sum(w*w for w in v.values())) or 1
        return {t:w/norm for t,w in v.items()}

    qvec=vector(terms)
    query_embedding=embed(terms) if dense else []
    normalized=normalize(query).lower() if dense else ""
    scores=[]
    for d,m in zip(docs,metrics):
        k=1.2*(.25+.75*d.total()/avg)
        bm=sum(idf[t]*2.2*d[t]/(d[t]+k) for t in qvec if d[t])
        cosine=sum(qvec.get(t,0)*w for t,w in vector(d).items())
        aliases = [m["label"],*m["aliases"],*m.get("custom_aliases",[])]
        exact=any(alias.lower() in query.lower() for alias in aliases)
        semantic=alignment(query_embedding,encoder()["metrics"].get(m["id"],[])) if dense else 0
        grounded = dense and any(a.lower() in normalized for a in aliases)
        evidence = support.get(m["id"],0)
        if bm or exact or semantic>.60 or grounded or evidence:
            score = bm/(1+bm)+cosine+int(exact)+max(0,semantic)
            scores.append((score + 2*grounded + evidence,m))
    return [m for _,m in sorted(scores,key=lambda item:-item[0])[:limit]]

def chunks(body):
    for paragraph, text in enumerate(re.split(r"\n\s*\n",body.strip()),1):
        for offset in range(0,len(text),200):
            yield paragraph, offset, text[offset:offset+240]
            if offset+240>=len(text):
                break


def ranked_chunks(spec,query,*,dense=True,metric_ids=None):
    """Retrieve lexical/vector candidates, rerank and retain one citation per source."""
    terms=set(tokens(query))
    q=embed(sorted(terms)) if dense else []
    hits=[]
    for doc in spec.get("articles",[]):
        if metric_ids is not None and doc["metric"] not in metric_ids:
            continue
        title = set(tokens(doc["title"]))
        best = None
        for paragraph, offset, snippet in chunks(doc["body"]):
            d=set(tokens(snippet))
            common=terms & (title | d)
            semantic=alignment(q,embed(sorted(d | title))) if q else 0
            if not common and semantic<=.65:
                continue
            exact = bool(query.strip()) and query.lower() in (doc["title"]+" "+snippet).lower()
            coverage = len(common)/max(1,len(terms))
            density = len(terms & d)/math.sqrt(max(1,len(d)*len(terms)))
            score = 2*exact + coverage + density + .5*len(title & terms)/max(1,len(terms)) + max(0,semantic)
            reason = "原文匹配" if exact else "关键词与语义匹配" if common and semantic>.65 else "关键词匹配" if common else "语义匹配"
            if best is None or score>best[0]:
                best = (score, dict(title=doc["title"],metric=doc["metric"],body=snippet,
                                    paragraph=paragraph,offset=offset,reason=reason))
        if best:
            hits.append(best)
    return sorted(hits,key=lambda item:-item[0])


def passages(spec,query,*,metric_ids=None):
    return [doc for _,doc in ranked_chunks(spec,query,metric_ids=metric_ids)[:3]]
