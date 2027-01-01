"""Small synthetic retail retrieval smoke benchmark. No model calls."""
from pathlib import Path
import json
import sys
import argparse

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"backend"))
from app.semantic import SPEC
from app.retrieval import search,passages

cases={
    "paid_gmv":["本月营业额表现","上周的销售金额","当季流水如何","实付金额合计"],
    "paid_orders":["有几笔交易","已支付订单量","按地区统计成交多少单","去重单数明细"],
    "units":["上个月出货量","售出数量统计","哪个品类销量最高","今天卖了几件"],
    "aov":["一单多少钱呢","单笔消费水平","各门店客单价","平均每单开销"],
    "refund_amount":["一共退还货款多少","本周返款情况","客户退钱统计","退款金额按日汇总"]
}

# Handwritten paraphrases outside the training phrase list. Do not tune on this set.
transfer={
    "paid_gmv":["销售入账总计","商店收了多少钱","昨日交易总值"],
    "paid_orders":["合并重复订单后还剩几笔","完成支付的单子有几个","买卖一共多少次"],
    "units":["货物卖出了多少","成交商品总件量","顾客买走的商品总数"],
    "aov":["一笔订单平均要花多少钱","每个单子平均消费几元","按订单算平均金额"],
    "refund_amount":["原路返还多少钱","给买家退回了几元","售后款项统计"]
}

def measure(dense,samples=cases):
    failed=[]
    total=0
    for expected,questions in samples.items():
        for question in questions:
            total+=1
            hits=search(SPEC,question,limit=1,dense=dense)
            if not hits or hits[0]["id"]!=expected:
                failed.append(question)
    return {"top1":total-len(failed),"n":total,"failures":failed}

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,default=ROOT/"evals"/"retrieval-report.json")
    args=parser.parse_args()
    report={"scope":"Synthetic synonym regression, terms overlap encoder training. Not an independent evaluation.",
            "lexical":measure(False),"hybrid":measure(True)}
    report["additional_paraphrases"]={"lexical":measure(False,transfer),"hybrid":measure(True,transfer)}
    docs=[dict(metric=k,title=k,body=v[1]) for k,v in cases.items()]
    report["document_hits"]=sum(bool(passages({"articles":docs},v[1])) and passages({"articles":docs},v[1])[0]["metric"]==k for k,v in cases.items())
    print(json.dumps(report,ensure_ascii=False,indent=2))
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
