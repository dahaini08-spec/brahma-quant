# 情绪引擎stub
# [OPTIONAL-MODULE 2026-11-16 苏摩111]
def get_sentiment(*args, **kwargs):
    return {}

# [FIX 2026-11-18 接口对齐] 加 get_sentiment_score 别名，消除brahma_core_step4 [WARN]
def get_sentiment_score(ms=None, signal_dir=None, *args, **kwargs):
    return (0, 'neutral')
