"""Compare fashion trends using complete months in the Doris warehouse."""

from __future__ import annotations

import altair as alt
import pandas as pd
import streamlit as st

import queries as q
from hm_recommendations.labels import bilingual, translations

VIEWS = ("热门款持续时间", "风格跨年", "年龄组流行先后")
AGE_LABELS = {"18-24": "18–24 岁", "25-34": "25–34 岁", "35+": "35 岁及以上"}
COLORS = ["#a51c3d", "#4e7082", "#b47726"]

# Rank only after collapsing all colours, patterns and age bands for a style.
_RANKS = """
    WITH monthly AS (
        SELECT product_type_name AS category, purchase_month AS m, product_code, SUM(item_count) AS items
        FROM dws_fashion_month
        WHERE product_code IS NOT NULL {condition}
        GROUP BY product_type_name, purchase_month, product_code
    ), ranked AS (
        SELECT *, ROW_NUMBER() OVER (PARTITION BY category, m ORDER BY items DESC, product_code) AS pos,
               COUNT(*) OVER (PARTITION BY category, m) AS styles
        FROM monthly
    ), leaders AS (
        SELECT * FROM ranked WHERE pos <= 20 AND styles >= 20
    )
"""


def retention() -> pd.DataFrame:
    return q.read(_RANKS.format(condition="") + """
        , appearances AS (
            SELECT *, LEAD(m) OVER (PARTITION BY category, product_code ORDER BY m) AS next_appearance
            FROM leaders
        ), lists AS (
            SELECT category, m, SUM(IF(MONTHS_DIFF(next_appearance, m) = 1, 1, 0)) AS kept
            FROM appearances GROUP BY category, m
        ), adjacent AS (
            SELECT *, LEAD(m) OVER (PARTITION BY category ORDER BY m) AS next_list FROM lists
        )
        SELECT category, COUNT(*) AS comparisons, SUM(kept) AS retained,
               COUNT(*) * 20 AS slots, SUM(kept) / CAST(20 * COUNT(*) AS DOUBLE) AS rate
        FROM adjacent WHERE MONTHS_DIFF(next_list, m) = 1
        GROUP BY category ORDER BY comparisons DESC, rate DESC, category
    """)


def streaks(category: str) -> pd.DataFrame:
    # Subtracting the ordinal makes each uninterrupted run share one key.
    return q.read(_RANKS.format(condition="AND product_type_name = %s") + """
        , runs AS (
            SELECT *, YEAR(m) * 12 + MONTH(m) - ROW_NUMBER() OVER (
                PARTITION BY product_code ORDER BY m
            ) AS run_id FROM leaders
        ), spells AS (
            SELECT CAST(product_code AS STRING) AS code, MIN(m) AS start_month, MAX(m) AS end_month,
                   COUNT(*) AS months_in_top, MIN(pos) AS best_rank
            FROM runs GROUP BY product_code, run_id
        )
        SELECT *, COUNT(*) OVER (PARTITION BY months_in_top) AS spell_count FROM spells
        ORDER BY months_in_top DESC, start_month, code
    """, (category,))


def pattern_months(category: str, *, by_age: bool) -> pd.DataFrame:
    """Keep a zero for an absent pattern, a gap for an insufficient category sample."""
    bands = ("SELECT '18-24' AS band UNION ALL SELECT '25-34' UNION ALL SELECT '35+'"
             if by_age else "SELECT 'all' AS band")
    base = f"""
        WITH bands AS ({bands}), calendar AS (
            SELECT calendar_date AS m FROM dim_date
            WHERE day_num = 1 AND calendar_date BETWEEN '2018-10-01' AND '2020-08-01'
        ), counts AS (
            SELECT purchase_month AS m, {"age_band" if by_age else "'all'"} AS band,
                   graphical_appearance_name AS pattern, SUM(item_count) AS items
            FROM dws_fashion_month WHERE product_type_name = %s
            GROUP BY purchase_month, graphical_appearance_name {", age_band" if by_age else ""}
        ), patterns AS (
            SELECT pattern, SUM(items) AS volume FROM counts GROUP BY pattern
        ), totals AS (
            SELECT m, band, SUM(items) AS total FROM counts GROUP BY m, band
        ), samples AS (
            SELECT c.m, b.band, p.pattern, p.volume, COALESCE(t.total, 0) AS total,
                   COALESCE(a.items, 0) AS items,
                   IF(t.total >= 100, COALESCE(a.items, 0) / CAST(t.total AS DOUBLE), NULL) AS share,
                   IF(t.total >= 100 AND a.items * 20 >= t.total, 1, 0) AS hit
            FROM calendar c CROSS JOIN bands b CROSS JOIN patterns p
            LEFT JOIN totals t ON c.m = t.m AND b.band = t.band
            LEFT JOIN counts a ON c.m = a.m AND b.band = a.band AND p.pattern = a.pattern
        )
    """
    if by_age:
        query = """
            , consecutive AS (
                SELECT *, LEAD(hit) OVER (PARTITION BY pattern, band ORDER BY m) AS next_hit FROM samples
            ), starts AS (
                SELECT *, MIN(IF(hit = 1 AND next_hit = 1, m, NULL)) OVER (PARTITION BY pattern, band) AS onset
                FROM consecutive
            )
            SELECT *, MONTHS_DIFF(onset, MIN(IF(band = '18-24', onset, NULL))
                      OVER (PARTITION BY pattern)) AS offset_months
            FROM starts ORDER BY volume DESC, pattern, band, m
        """
    else:
        query = """
            , paired AS (
                SELECT *, LEAD(total, 12) OVER (PARTITION BY pattern ORDER BY m) AS later_total,
                       LEAD(share, 12) OVER (PARTITION BY pattern ORDER BY m) AS later_share,
                       LEAD(hit, 12) OVER (PARTITION BY pattern ORDER BY m) AS later_hit
                FROM samples
            )
            SELECT *, COUNT(IF(total >= 100 AND later_total >= 100, 1, NULL)) OVER (PARTITION BY pattern) AS comparable,
                   COUNT(IF(hit = 1 AND later_hit = 1, 1, NULL)) OVER (PARTITION BY pattern) AS recurring
            FROM paired ORDER BY volume DESC, pattern, m
        """
    return q.read(base + query, (category,))


def _duration(category: str) -> None:
    st.subheader("哪些品类需要更频繁地上线新款？哪些款式可以延续或多出？")
    st.caption("通过次月留榜率判断哪些品类更替快、需要更频繁地上线新款；通过连续在榜月数定位表现稳定、可以延续或多出的款式。每月按购买件数取前 20 款，相邻两月都满 20 款才比较。")
    summary = retention().copy()
    selected = summary[summary.category == category]
    if selected.empty:
        st.info("该类型没有连续两个月都满 20 款的榜单，无法比较次月留榜率。")
    else:
        row = selected.iloc[0]
        with st.container(horizontal=True):
            st.metric("次月留榜率", f"{row.rate:.2%}", border=True)
            st.metric("留榜名额 / 可比名额", f"{row.retained} / {row.slots}", border=True)
            st.metric("可比相邻月份对数", int(row.comparisons), border=True)

    runs = streaks(category)
    if not runs.empty:
        st.subheader("同一款式能连续留榜多久？")
        distribution = runs[["months_in_top", "spell_count"]].drop_duplicates()
        chart = alt.Chart(distribution).mark_bar(color=COLORS[0], cornerRadiusEnd=3, size=25).encode(
            x=alt.X("months_in_top:O", title="连续在榜月数", sort="ascending", axis=alt.Axis(labelAngle=0)),
            y=alt.Y("spell_count:Q", title="上榜段数", axis=alt.Axis(tickMinStep=1)),
            tooltip=[alt.Tooltip("months_in_top:O", title="连续在榜月数"),
                     alt.Tooltip("spell_count:Q", title="上榜段数", format=",")],
        )
        st.altair_chart(chart.properties(height=175).configure_view(stroke=None), width="stretch")
        st.caption("每段从进入前 20 到离榜为止。落榜后再次进入会另算一段，月份缺失或不足 20 款也会中断。只统计观察期内的月份。")
        codes = runs.code.unique().tolist()
        code = st.selectbox("查看款式编号", codes)
        current = runs[runs.code == code].drop(columns="spell_count").sort_values("start_month")
        st.dataframe(current.rename(columns={
            "code": "款式编号", "start_month": "开始月", "end_month": "结束月",
            "months_in_top": "连续在榜月数", "best_rank": "最高排名",
        }), hide_index=True, width="stretch")
    if not summary.empty:
        st.subheader("各类型次月留榜对比")
        summary["category"] = summary.category.map(lambda value: bilingual(value, "product_type_name"))
        st.dataframe(summary.rename(columns={
            "category": "商品类型", "comparisons": "可比月份对数", "retained": "留榜名额",
            "slots": "可比名额", "rate": "次月留榜率",
        }), column_config={"次月留榜率": st.column_config.ProgressColumn(min_value=0, max_value=1, format="percent")},
            hide_index=True, width="stretch")
    st.caption("榜单变化也受库存和上下架影响，留榜月数不能直接推定上新周期。")


def _curve(data: pd.DataFrame, by_age: bool) -> None:
    chart = alt.Chart(data).mark_line(point=True, strokeWidth=2).encode(
        x=alt.X("m:T", title=None, axis=alt.Axis(format="%Y-%m", labelOverlap=True)),
        y=alt.Y("share:Q", title="图案占比", axis=alt.Axis(format=".0%")),
        color=alt.Color("group:N", title=None, scale=alt.Scale(range=COLORS),
                        legend=alt.Legend(orient="bottom") if by_age else None),
        tooltip=[alt.Tooltip("m:T", title="月份", format="%Y-%m"), alt.Tooltip("group:N", title="人群"),
                 alt.Tooltip("total:Q", title="类型件数", format=","), alt.Tooltip("items:Q", title="图案件数", format=","),
                 alt.Tooltip("share:Q", title="图案占比", format=".2%")],
    )
    line = alt.Chart(pd.DataFrame({"threshold": [0.05]})).mark_rule(
        color="#86796c", strokeDash=[5, 4]
    ).encode(y="threshold:Q")
    st.altair_chart((chart + line).properties(height=250).configure_view(stroke=None), width="stretch")


def _relative(row: pd.Series) -> str:
    if pd.isna(row.onset):
        return "未观察到"
    if row.band == "18-24":
        return "参照组"
    if pd.isna(row.offset_months):
        return "参照组未达标"
    n = int(row.offset_months)
    return "同期" if n == 0 else f"{'晚' if n > 0 else '早'} {abs(n)} 个月"


def _age_summary(groups: pd.DataFrame, category: str, pattern: str) -> str:
    labels = translations()
    product = labels.get(("product_type_name", category), category)
    design = labels.get(("graphical_appearance_name", pattern), pattern)
    style = f"{design} {product}"
    missing = groups.onset.isna()
    if missing.any():
        names = "三个年龄组" if missing.all() else "、".join(groups.loc[missing, "group"]) + "组"
        return (f"**{style}** 在 {names} 未观察到连续两个月达标。"
                "目前无法判断三个年龄组的流行先后，分批上新还需要更多依据。")
    if groups.onset.nunique() == 1:
        return (f"**{style}** 在三个年龄组首次连续达标的起始月相同（{groups.onset.iloc[0]:%Y-%m}）。"
                "可以评估同步上新，现有数据没有显示哪个年龄组更早。")

    first = groups.onset == groups.onset.min()
    leaders = "、".join(groups.loc[first, "group"])
    gaps = groups.loc[~first, "offset_months"] - groups.loc[first, "offset_months"].iloc[0]
    if len(gaps) == 2 and gaps.nunique() == 1:
        difference = f"比另外两组早 **{int(gaps.iloc[0])} 个月**"
    else:
        difference = f"比下一组早 **{int(gaps.min())} 个月**"
    return (f"**{style}** 在 **{leaders}** 组最先连续两个月达标，{difference}。\n\n"
            "设计下一款时，可先评估这些顾客的需求，再看其他年龄组是否也持续走热，决定是否分批上新。")


def _age_comparison(data: pd.DataFrame, category: str, pattern: str) -> None:
    st.subheader("新款先面向哪个年龄组，是否要分批上新？")
    groups = data.drop_duplicates("band").copy()
    st.info(_age_summary(groups, category, pattern))
    # The query supplies every calendar month, including gaps in the sample.
    second_share = data.groupby("band").share.shift(-1)
    start = data.m == data.onset
    groups["relative"] = groups.apply(_relative, axis=1)
    groups["onset"] = groups.onset.map(lambda d: "未观察到" if pd.isna(d) else f"{d:%Y-%m}")
    for title, shares in (("首月占比", data.share), ("次月占比", second_share)):
        rates = shares[start].set_axis(data.loc[start, "band"])
        groups[title] = groups.band.map(rates).map(lambda v: "—" if pd.isna(v) else f"{v:.2%}")
    st.dataframe(groups[["group", "onset", "首月占比", "次月占比", "relative"]].rename(columns={
        "group": "年龄组", "onset": "首次连续达标的起始月", "relative": "相对 18–24 岁",
    }), hide_index=True, width="stretch")
    st.caption("年龄取自客户资料快照。观察期开始前的热度未知，达标先后不能证明人群间传播。上新频率还需结合「热门款持续时间」判断。")


def _overview(data: pd.DataFrame, by_age: bool) -> None:
    if by_age:
        starts = data.drop_duplicates(["pattern", "band"]).copy()
        starts["onset"] = starts.onset.map(lambda d: "未观察到" if pd.isna(d) else f"{d:%Y-%m}")
        table = starts.pivot(index="pattern", columns="band", values="onset").rename(columns=AGE_LABELS)
        table = table.reindex(data.pattern.unique()).reset_index()
        st.caption("各图案首次连续两个月达标的起始月。未观察到包括样本不足或未连续达标。")
    else:
        table = data.drop_duplicates("pattern")[["pattern", "recurring", "comparable"]].copy()
        table.loc[table.comparable == 0, "recurring"] = None
        table = table.rename(columns={"recurring": "两年均达标月份对数", "comparable": "可比月份对数"})
    table["pattern"] = table.pattern.map(lambda v: bilingual(v, "graphical_appearance_name"))
    st.dataframe(table.rename(columns={"pattern": "图案"}), hide_index=True, width="stretch")


def _pattern(category: str, by_age: bool, filters) -> None:
    series = pattern_months(category, by_age=by_age)
    if series.empty:
        st.info("完整月份内没有该类型的购买记录。")
        return
    patterns = series.pattern.unique().tolist()
    example = by_age and category == "T-shirt" and "Embroidery" in patterns
    pattern = filters.selectbox("图案", patterns, index=patterns.index("Embroidery") if example else 0,
                                key=f"fashion_pattern_{category}",
                                format_func=lambda v: bilingual(v, "graphical_appearance_name"))
    st.caption("当月该人群购买这类商品至少 100 件，且所选图案占比达到 5%，记为达标。样本不足的月份留空。")
    data = series[series.pattern == pattern].copy()
    data["group"] = data.band.map(AGE_LABELS).fillna("全部年龄")
    data["share"] = data.share.astype(float)
    if by_age:
        _age_comparison(data, category, pattern)
    else:
        first = data.iloc[0]
        st.metric("两年同月均达标 / 可比月份", f"{first.recurring} / {first.comparable}" if first.comparable else "暂无可比月份")
        st.caption("结合月度曲线区分持续常见与季节性重现，为下一季选图案。仅能比较相隔一年的 11 对同月，尚无法确认多年规律。")
    with st.expander("比较全部图案的达标时间" if by_age else "比较全部图案的跨年重现情况"):
        _overview(series, by_age)
    if data.share.notna().any():
        _curve(data, by_age)
    else:
        st.info("各月的类型购买样本都不足 100 件，无法绘制占比。")
    if by_age:
        detail = data[["m", "group", "total", "items", "share", "hit"]].copy()
        detail["hit"] = detail.hit.map({0: "未达标", 1: "达标"}).mask(detail.total < 100, "样本不足")
        detail.columns = ["月份", "年龄组", "类型件数", "图案件数", "图案占比", "判断"]
        rates = ["图案占比"]
    else:
        pairs = data[data.later_total.notna()].copy()
        pairs["m"] = pairs.m.map(lambda d: f"{d:%Y-%m} / {d.year + 1}-{d.month:02d}")
        pairs["status"] = (pairs.hit * pairs.later_hit).map({0: "未同时达标", 1: "均达标"}).mask(
            (pairs.total < 100) | (pairs.later_total < 100), "样本不足")
        pairs["later_total"] = pairs.later_total.astype(int)
        detail = pairs[["m", "total", "share", "later_total", "later_share", "status"]].copy()
        detail.columns = ["跨年同月", "首年类型件数", "首年占比", "次年类型件数", "次年占比", "判断"]
        rates = ["首年占比", "次年占比"]
    st.dataframe(detail, column_config={name: st.column_config.NumberColumn(format="percent") for name in rates},
                 hide_index=True, width="stretch")
    months = data.loc[data["items"] > 0, "m"].drop_duplicates().sort_values(ascending=False).tolist()
    if months:
        month = st.selectbox("按月查找该图案的款式", months, index=None, format_func=lambda d: f"{d:%Y-%m}",
                             placeholder="选择月份，查看该类型的款式编号")
        if month:
            styles = q.read("""
                SELECT CAST(product_code AS STRING) AS code, SUM(item_count) AS items FROM dws_fashion_month
                WHERE product_type_name = %s AND graphical_appearance_name = %s AND purchase_month = %s
                GROUP BY product_code ORDER BY items DESC, product_code
            """, (category, pattern, month))
            st.dataframe(styles.rename(columns={"code": "款式编号", "items": "全龄购买件数"}), hide_index=True, width="stretch")


def render() -> None:
    st.caption("2018-10 至 2020-08 · 23 个完整自然月 · 全渠道")
    view = st.radio("分析视角", VIEWS, index=0, horizontal=True)
    types = q.read("""
        SELECT product_type_name AS category FROM dws_fashion_month
        GROUP BY product_type_name ORDER BY SUM(item_count) DESC, category
    """).category.tolist()
    if not types:
        st.info("暂无完整月份的商品数据。")
        return
    filters = st.container(horizontal=True)
    category = filters.selectbox("商品类型", types, index=types.index("T-shirt") if "T-shirt" in types else 0,
                                 format_func=lambda value: bilingual(value, "product_type_name"))
    if view == VIEWS[0]:
        _duration(category)
    else:
        _pattern(category, view == VIEWS[2], filters)
