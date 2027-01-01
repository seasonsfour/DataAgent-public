"""Train a compact retail dual encoder on curated synonym pairs. Offline, NumPy only."""
import json,re
from pathlib import Path
import numpy as np

groups={
    "paid_gmv":"销售额 营业额 成交额 流水 收入总额 成交金额 实付金额 营收 卖了多少钱 缴付金额 支付金额 GMV",
    "paid_orders":"订单数 去重单数 成交笔数 几笔交易 交易单量 支付笔数 成交多少单 下单笔数 几单 多少笔 购买次数",
    "units":"销量 件数 售出数量 卖出多少件 卖了几件 发货数量 商品数量 出货量 卖掉几件",
    "aov":"客单价 平均每单 单均消费 每笔均价 一单多少钱 平均客单 单笔消费 平均消费 每笔交易平均 每单花费",
    "refund_amount":"退款 退钱 退回金额 返款 退给顾客 退了多少钱 退还货款 返还金额 售后退回 已退金额"
}

def train():
    vocab={}
    labels=[]
    samples=[]
    for i,line in enumerate(groups.values()):
        for phrase in line.lower().split():
            ids=[vocab.setdefault(w,len(vocab)) for w in re.findall('[a-z]+|[一-龥]{2,3}',phrase) if w.isascii()]
            ids.extend(vocab.setdefault(phrase[j:j+k],len(vocab)) for k in (1,2,3) for j in range(len(phrase)-k+1) if not phrase.isascii())
            samples.append(ids)
            labels.append(i)
    x=np.zeros((len(samples),len(vocab)))
    for row,ids in zip(x,samples): row[ids]=1/len(ids)
    y=np.eye(len(groups))[labels]
    rng=np.random.default_rng(42)
    enc=rng.normal(0,.1,(len(vocab),16))
    docs=rng.normal(0,.1,(len(groups),16))
    for _ in range(600):
        h=x@enc
        logits=h@docs.T
        p=np.exp(logits-logits.max(axis=1,keepdims=True))
        grad=(p/p.sum(axis=1,keepdims=True)-y)/len(samples)
        enc-=.8*(x.T@grad@docs+.0001*enc)
        docs-=.8*(grad.T@h+.0001*docs)
    return {key:dict(zip(keys,v.round(6).tolist())) for key,keys,v in
            [("tokens",vocab,enc),("metrics",groups,docs)]}

if __name__=="__main__":
    dest=Path(__file__).resolve().parents[1]/"backend/app/retail_vectors.json"
    dest.write_text(json.dumps(train(),ensure_ascii=False,indent=None),encoding="utf8")
