"""
rf_predictor_engine.py — 随机森林多步预测 + RSI背离预警
[P2 2026-11-18 苏摩111] ATMQuant解码23思路融合

功能:
  1. RF多步预测: 预测未来1~20根K线的价格轨迹方向概率（纯numpy，无sklearn依赖）
     - 使用 Bootstrap Bagging + 决策树（numpy手写）
     - OOB残差自校准90%/95%预测带
     - 与HAR-RV组合: HAR-RV给幅度 + RF给方向概率 = 高置信预测带

  2. RSI周期背离预警:
     - 1D RSI<35 且 1H RSI>60 = 熊市反弹（禁止追多）
     - 1D RSI>70 且 1H RSI<40 = 牛市回调（禁止追空）
     - 输出: rsi_divergence_flag / rsi_divergence_type

架构位置: brahma_state_refresh.py → state注入
"""
import numpy as np
import time
from typing import Optional


# ═══════════════════════════════════════════════════════════
# 1. 轻量决策树（无sklearn，纯numpy）
# ═══════════════════════════════════════════════════════════

class _NanoTree:
    """单棵决策树，仅用于回归，深度≤5，纯numpy实现"""
    def __init__(self, max_depth=5, min_samples=3):
        self.max_depth = max_depth
        self.min_samples = min_samples
        self.tree_ = None

    def _best_split(self, X, y):
        best_feat, best_thr, best_score = -1, 0, float('inf')
        n_feats = X.shape[1]
        # 随机子集特征（max_features=sqrt）
        n_try = max(1, int(np.sqrt(n_feats)))
        feats = np.random.choice(n_feats, n_try, replace=False)
        for f in feats:
            vals = np.unique(X[:, f])
            if len(vals) < 2:
                continue
            thrs = (vals[:-1] + vals[1:]) / 2
            for thr in thrs[::max(1, len(thrs)//5)]:  # 最多5个候选阈值
                left = y[X[:, f] <= thr]
                right = y[X[:, f] > thr]
                if len(left) < self.min_samples or len(right) < self.min_samples:
                    continue
                score = len(left)*np.var(left) + len(right)*np.var(right)
                if score < best_score:
                    best_feat, best_thr, best_score = f, thr, score
        return best_feat, best_thr

    def _build(self, X, y, depth):
        if depth >= self.max_depth or len(y) < self.min_samples * 2:
            return float(np.mean(y))
        f, thr = self._best_split(X, y)
        if f == -1:
            return float(np.mean(y))
        mask = X[:, f] <= thr
        return {'f': f, 'thr': thr,
                'left':  self._build(X[mask],  y[mask],  depth+1),
                'right': self._build(X[~mask], y[~mask], depth+1)}

    def fit(self, X, y):
        self.tree_ = self._build(X, y, 0)
        return self

    def _predict_one(self, x, node):
        if not isinstance(node, dict):
            return node
        return self._predict_one(x, node['left'] if x[node['f']] <= node['thr'] else node['right'])

    def predict(self, X):
        return np.array([self._predict_one(x, self.tree_) for x in X])


# ═══════════════════════════════════════════════════════════
# 2. Bootstrap RF（Bagging + OOB）
# ═══════════════════════════════════════════════════════════

class NanoRF:
    """轻量RandomForest，n_estimators=20，纯numpy"""
    def __init__(self, n_estimators=20, max_depth=5, min_samples=3):
        self.n_estimators = n_estimators
        self.max_depth = max_depth
        self.min_samples = min_samples
        self.trees_ = []
        self.oob_scores_ = []

    def fit(self, X, y):
        n = len(X)
        self.trees_ = []
        oob_preds = np.full(n, np.nan)
        oob_counts = np.zeros(n)
        for _ in range(self.n_estimators):
            idx = np.random.choice(n, n, replace=True)
            oob_idx = np.setdiff1d(np.arange(n), idx)
            tree = _NanoTree(self.max_depth, self.min_samples)
            tree.fit(X[idx], y[idx])
            self.trees_.append(tree)
            if len(oob_idx) > 0:
                preds = tree.predict(X[oob_idx])
                for i, oi in enumerate(oob_idx):
                    if np.isnan(oob_preds[oi]):
                        oob_preds[oi] = preds[i]
                    else:
                        oob_preds[oi] = (oob_preds[oi] * oob_counts[oi] + preds[i]) / (oob_counts[oi] + 1)
                    oob_counts[oi] += 1
        # OOB R²
        valid = ~np.isnan(oob_preds)
        if valid.sum() > 5:
            ss_res = np.sum((y[valid] - oob_preds[valid])**2)
            ss_tot = np.sum((y[valid] - np.mean(y[valid]))**2)
            self.oob_r2_ = float(1 - ss_res / (ss_tot + 1e-9))
            self.oob_residuals_ = (y[valid] - oob_preds[valid])
        else:
            self.oob_r2_ = 0.0
            self.oob_residuals_ = np.array([0.0])
        return self

    def predict(self, X):
        preds = np.array([t.predict(X) for t in self.trees_])
        return preds.mean(axis=0), preds.std(axis=0)


# ═══════════════════════════════════════════════════════════
# 3. 特征工程
# ═══════════════════════════════════════════════════════════

def _build_features(closes: np.ndarray, n_lag: int = 10) -> tuple:
    """从收盘价序列构建特征矩阵"""
    closes = np.array(closes, dtype=float)
    rets = np.diff(np.log(closes + 1e-9))  # log returns

    X_rows, y_rows = [], []
    for i in range(n_lag, len(rets) - 1):
        feats = []
        # 滞后收益率特征
        for lag in range(1, n_lag + 1):
            feats.append(rets[i - lag])
        # 技术特征
        window = rets[i-n_lag:i]
        feats.append(float(np.mean(window)))          # 均值
        feats.append(float(np.std(window)))           # 波动率
        feats.append(float(np.sum(window > 0) / n_lag))  # 上涨比例
        # 价格位置
        p_window = closes[i-n_lag:i+1]
        feats.append(float((closes[i] - p_window.min()) / (p_window.max() - p_window.min() + 1e-9)))
        X_rows.append(feats)
        y_rows.append(rets[i])  # 预测下一期收益率

    return np.array(X_rows), np.array(y_rows)


# ═══════════════════════════════════════════════════════════
# 4. 主函数：RF多步预测
# ═══════════════════════════════════════════════════════════

def run_rf_prediction(closes: list, n_steps: int = 20, seed: int = 42) -> dict:
    """
    ATMQuant解码23思路：RF多步预测未来n_steps根K线

    Returns:
        dict:
            direction_proba: 下行概率（0~1，>0.5=看空）
            pred_path: 预测价格路径（n_steps个价格）
            band_90_lo/hi: 90%预测带
            band_95_lo/hi: 95%预测带
            oob_r2: OOB拟合优度
            signal: 'BEAR'|'BULL'|'NEUTRAL'
            confidence: 'HIGH'|'MID'|'LOW'
    """
    t0 = time.time()
    np.random.seed(seed)

    closes = np.array(closes, dtype=float)
    if len(closes) < 30:
        return {'signal': 'NEUTRAL', 'confidence': 'LOW', 'direction_proba': 0.5,
                'pred_path': [], 'oob_r2': 0.0, 'elapsed_ms': 0}

    X, y = _build_features(closes, n_lag=10)
    if len(X) < 20:
        return {'signal': 'NEUTRAL', 'confidence': 'LOW', 'direction_proba': 0.5,
                'pred_path': [], 'oob_r2': 0.0, 'elapsed_ms': 0}

    rf = NanoRF(n_estimators=20, max_depth=5)
    rf.fit(X, y)

    # OOB残差分位数（用于预测带校准）
    res_90 = float(np.percentile(np.abs(rf.oob_residuals_), 90)) if len(rf.oob_residuals_) > 2 else 0.01
    res_95 = float(np.percentile(np.abs(rf.oob_residuals_), 95)) if len(rf.oob_residuals_) > 2 else 0.015

    # 多步滚动预测
    sim_closes = list(closes.copy())
    pred_means, pred_stds = [], []

    for step in range(n_steps):
        c = np.array(sim_closes)
        rets_tmp = np.diff(np.log(c + 1e-9))
        i = len(rets_tmp) - 1
        n_lag = 10
        if i < n_lag:
            break
        window = rets_tmp[i-n_lag+1:i+1]
        p_win = c[i-n_lag+1:i+1]

        feats = list(rets_tmp[i-n_lag+1:i+1])
        feats.append(float(np.mean(window)))
        feats.append(float(np.std(window)))
        feats.append(float(np.sum(window > 0) / n_lag))
        feats.append(float((c[-1] - p_win.min()) / (p_win.max() - p_win.min() + 1e-9)))

        X_pred = np.array([feats])
        mean_ret, std_ret = rf.predict(X_pred)
        pred_means.append(float(mean_ret[0]))
        pred_stds.append(float(std_ret[0]))
        # 推进价格
        next_price = sim_closes[-1] * np.exp(mean_ret[0])
        sim_closes.append(float(next_price))

    # 预测路径
    pred_path = sim_closes[len(closes):]
    if not pred_path:
        return {'signal': 'NEUTRAL', 'confidence': 'LOW', 'direction_proba': 0.5,
                'pred_path': [], 'oob_r2': round(rf.oob_r2_, 3), 'elapsed_ms': 0}

    # 方向概率（下行=看空）
    total_ret = sum(pred_means)
    vol_adj = np.std(pred_means) * np.sqrt(n_steps) if pred_means else 0.01
    # z-score到概率
    z = total_ret / (vol_adj + 1e-9)
    from math import erf, sqrt
    p_up = 0.5 * (1 + erf(z / sqrt(2)))
    p_down = 1 - p_up

    # [P0 2026-11-20 苏摩111] 双重保护阀门
    # 阀门1：oob_r2 < 0 → 模型比随机猜还差（过拟合/数据不足），强制降级为NEUTRAL
    # 阀门2：proba=1.0/0.0 极端值 → z-score溢出的数值异常，截断到0.90
    # 根因：BTC当前 oob_r2=-0.196 + p_down=1.0 → step11强制把LONG ENTER→WATCH，属于噪声封禁
    if rf.oob_r2_ < 0:
        # 模型不可信，输出NEUTRAL，不影响方向决策
        return {
            'signal': 'NEUTRAL', 'confidence': 'LOW', 'direction_proba': 0.5,
            'p_up': 0.5,
            'pred_path': [],
            'band_90_lo': None, 'band_90_hi': None,
            'band_95_lo': None, 'band_95_hi': None,
            'oob_r2': round(rf.oob_r2_, 3),
            'elapsed_ms': int((time.time() - t0) * 1000),
            '_note': f'oob_r2={rf.oob_r2_:.3f}<0 模型不可信→降级NEUTRAL',
        }
    # 阀门2：极端概率截断（防z-score溢出）
    p_down = min(p_down, 0.90)
    p_up   = max(p_up,   0.10)

    # 信号强度
    if abs(p_up - 0.5) > 0.2:
        confidence = 'HIGH'
    elif abs(p_up - 0.5) > 0.1:
        confidence = 'MID'
    else:
        confidence = 'LOW'

    signal = 'BEAR' if p_down > 0.55 else ('BULL' if p_up > 0.55 else 'NEUTRAL')

    # 预测带（基于OOB残差校准）
    base = closes[-1]
    cumulative_ret = np.cumsum(pred_means)
    path_prices = [base * np.exp(r) for r in cumulative_ret]
    band_90_lo = min(path_prices) * (1 - res_90)
    band_90_hi = max(path_prices) * (1 + res_90)
    band_95_lo = min(path_prices) * (1 - res_95)
    band_95_hi = max(path_prices) * (1 + res_95)

    elapsed_ms = int((time.time() - t0) * 1000)

    return {
        'signal':          signal,
        'confidence':      confidence,
        'direction_proba': round(p_down, 3),   # >0.5=看空
        'p_up':            round(p_up, 3),
        'pred_path':       [round(p, 2) for p in path_prices[:5]],  # 只存前5步
        'band_90_lo':      round(band_90_lo, 1),
        'band_90_hi':      round(band_90_hi, 1),
        'band_95_lo':      round(band_95_lo, 1),
        'band_95_hi':      round(band_95_hi, 1),
        'oob_r2':          round(rf.oob_r2_, 3),
        'elapsed_ms':      elapsed_ms,
    }


# ═══════════════════════════════════════════════════════════
# 5. RSI周期背离预警
# ═══════════════════════════════════════════════════════════

def calc_rsi_divergence(rsi_1h: Optional[float], rsi_4h: Optional[float],
                        rsi_1d: Optional[float], rsi_15m: Optional[float] = None) -> dict:
    """
    RSI周期背离预警（ATMQuant思路 + 40年实战经验）

    熊市反弹: 1D RSI<35 + 1H RSI>60 → 大周期熊 + 短线超买 → 禁止追多，等回落
    牛市回调: 1D RSI>70 + 1H RSI<40 → 大周期牛 + 短线超卖 → 禁止追空，等回升
    动量顶背离: 1H RSI>75 + 15M RSI>80 → 超买共振 → 警惕反转
    """
    result = {
        'rsi_divergence_flag': False,
        'rsi_divergence_type': 'NONE',
        'rsi_divergence_note': '',
        'rsi_action_block':    None,  # 'NO_LONG' | 'NO_SHORT' | None
    }

    r1h = float(rsi_1h or 50)
    r1d = float(rsi_1d or 50)
    r4h = float(rsi_4h or 50)
    r15m = float(rsi_15m or 50)

    # 熊市反弹特征：日线超卖 + 短线超买
    if r1d < 35 and r1h > 60:
        result.update({
            'rsi_divergence_flag': True,
            'rsi_divergence_type': 'BEAR_BOUNCE',
            'rsi_divergence_note': f'熊市反弹: 1D_RSI={r1d:.0f}(超卖) + 1H_RSI={r1h:.0f}(偏强) → 禁止追多',
            'rsi_action_block':    'NO_LONG',
        })
    # 牛市回调特征：日线超买 + 短线超卖
    elif r1d > 70 and r1h < 40:
        result.update({
            'rsi_divergence_flag': True,
            'rsi_divergence_type': 'BULL_PULLBACK',
            'rsi_divergence_note': f'牛市回调: 1D_RSI={r1d:.0f}(超买) + 1H_RSI={r1h:.0f}(超卖) → 禁止追空',
            'rsi_action_block':    'NO_SHORT',
        })
    # 动量顶背离：短线超买共振
    elif r1h > 75 and r15m > 80:
        result.update({
            'rsi_divergence_flag': True,
            'rsi_divergence_type': 'MOMENTUM_TOP',
            'rsi_divergence_note': f'动量顶: 1H_RSI={r1h:.0f} + 15M_RSI={r15m:.0f} → 警惕反转',
            'rsi_action_block':    'NO_LONG',
        })
    # 动量底背离：短线超卖共振
    elif r1h < 25 and r15m < 20:
        result.update({
            'rsi_divergence_flag': True,
            'rsi_divergence_type': 'MOMENTUM_BOTTOM',
            'rsi_divergence_note': f'动量底: 1H_RSI={r1h:.0f} + 15M_RSI={r15m:.0f} → 警惕反弹',
            'rsi_action_block':    'NO_SHORT',
        })

    return result


# ═══════════════════════════════════════════════════════════
# 6. 与HAR-RV融合输出
# ═══════════════════════════════════════════════════════════

def run_rf_harv_fusion(closes: list, harv_lo: float, harv_hi: float,
                       rsi_1h=None, rsi_4h=None, rsi_1d=None, rsi_15m=None) -> dict:
    """
    RF预测 + HAR-RV融合（方向×幅度高置信预测带）
    - HAR-RV: 给波动率幅度区间 (harv_lo ~ harv_hi)
    - RF:     给方向概率 (direction_proba)
    - 融合:   若RF信号明确(>0.6)，收窄HAR-RV区间到同侧

    同时计算RSI背离预警
    """
    rf_result = run_rf_prediction(closes, n_steps=20)
    rsi_div = calc_rsi_divergence(rsi_1h, rsi_4h, rsi_1d, rsi_15m)

    # 融合逻辑
    p_down = rf_result.get('direction_proba', 0.5)
    rf_signal = rf_result.get('signal', 'NEUTRAL')
    rf_conf = rf_result.get('confidence', 'LOW')

    # 若RF方向明确且置信HIGH，收窄HAR-RV预测带
    fused_lo, fused_hi = harv_lo, harv_hi
    fusion_note = 'RF+HAR-RV中性叠加'

    if rf_signal == 'BEAR' and rf_conf in ('HIGH', 'MID'):
        # 看空：预测价格下行，HAR-RV区间取下半部
        mid = (harv_lo + harv_hi) / 2
        fused_hi = mid  # 收窄上沿到中位
        fusion_note = f'RF看空({p_down:.0%})×HAR-RV → 目标区间收窄至下半部'
    elif rf_signal == 'BULL' and rf_conf in ('HIGH', 'MID'):
        mid = (harv_lo + harv_hi) / 2
        fused_lo = mid
        fusion_note = f'RF看多({1-p_down:.0%})×HAR-RV → 目标区间收窄至上半部'

    result = {
        # RF预测
        'rf_signal':        rf_signal,
        'rf_confidence':    rf_conf,
        'rf_direction_proba': p_down,
        'rf_oob_r2':        rf_result.get('oob_r2', 0),
        'rf_band_90_lo':    rf_result.get('band_90_lo'),
        'rf_band_90_hi':    rf_result.get('band_90_hi'),
        'rf_elapsed_ms':    rf_result.get('elapsed_ms', 0),
        # 融合区间
        'fused_target_lo':  round(fused_lo, 1) if fused_lo else None,
        'fused_target_hi':  round(fused_hi, 1) if fused_hi else None,
        'fusion_note':      fusion_note,
        # RSI背离
        **rsi_div,
    }
    return result


# ═══════════════════════════════════════════════════════════
# 快速自测
# ═══════════════════════════════════════════════════════════
if __name__ == '__main__':
    import requests
    r = requests.get('https://fapi.binance.com/fapi/v1/klines?symbol=BTCUSDT&interval=1h&limit=120', timeout=5).json()
    closes = [float(x[4]) for x in r]
    print(f'BTC 1H closes: {len(closes)}根  最新={closes[-1]:.1f}')

    result = run_rf_harv_fusion(
        closes=closes, harv_lo=79660, harv_hi=80612,
        rsi_1h=63.4, rsi_4h=53.1, rsi_1d=30.7, rsi_15m=71.7
    )
    print('\n=== RF+HAR-RV融合结果 ===')
    for k, v in result.items():
        print(f'  {k}: {v}')
