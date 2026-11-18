# 情绪引擎stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111]
def get_sentiment(*args, **kwargs):
    return {}

# [FIX 2026-11-18 接口对齐 v2] get_sentiment_score返回dict，消除AttributeError
# 根因：brahma_core_block_b.py L201: extra_data['sentiment'].get('score',0) 期望dict
def get_sentiment_score(ms=None, signal_dir=None, *args, **kwargs):
    return {'score': 0, 'detail': 'neutral', 'available': False}
