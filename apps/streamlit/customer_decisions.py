"""Customer coverage and delayed repurchase for the H&M dashboard."""

from __future__ import annotations

from datetime import timedelta

import altair as alt
import pandas as pd
import streamlit as st

import queries as q


# Aggregate equal frequencies first. Include a whole group when its first
# customer falls inside the target, even if the last customer falls outside.
FREQUENCY_SQL = """
    WITH counts_by_day AS (
        SELECT SIZE(purchase_dates) AS days_bought, COUNT(*) AS buyers, SUM(item_count) AS items
        FROM dws_customer_purchase_dates
        WHERE SIZE(purchase_dates) > 0
        GROUP BY SIZE(purchase_dates)
    ), ranked AS (
        SELECT days_bought, buyers, items,
               SUM(buyers) OVER (ORDER BY days_bought DESC) - buyers AS buyers_before,
               SUM(buyers) OVER () AS all_buyers, SUM(items) OVER () AS all_items
        FROM counts_by_day
    ), targets AS (
        SELECT 5 AS target_pct UNION ALL SELECT 10 UNION ALL SELECT 20
    )
    SELECT target_pct, MIN(days_bought) AS min_days, SUM(buyers) AS customers,
           SUM(buyers) / NULLIF(CAST(MAX(all_buyers) AS DOUBLE), 0) AS customer_share,
           SUM(items) AS items, SUM(items) / NULLIF(CAST(MAX(all_items) AS DOUBLE), 0) AS item_share,
           MAX(all_buyers) AS total_customers, MAX(all_items) AS total_items
    FROM ranked CROSS JOIN targets
    WHERE buyers_before * 100 < all_buyers * target_pct
    GROUP BY target_pct ORDER BY target_pct
"""


COMEBACK_SQL = """
    WITH eligible AS (
        SELECT CAST(DATE_TRUNC(purchase_dates[1], 'month') AS DATE) AS first_month,
               DATEDIFF(purchase_dates[2], purchase_dates[1]) AS gap_days
        FROM dws_customer_purchase_dates
        WHERE purchase_dates[1] <= %s
    ), stats AS (
        SELECT first_month, COUNT(*) AS customers,
               COUNT(CASE WHEN gap_days > 90 OR gap_days IS NULL THEN 1 END) AS inactive,
               COUNT(CASE WHEN gap_days BETWEEN 91 AND 180 THEN 1 END) AS returned
        FROM eligible GROUP BY GROUPING SETS ((first_month), ())
    )
    SELECT first_month, customers, inactive, returned,
           returned / NULLIF(CAST(inactive AS DOUBLE), 0) AS return_rate
    FROM stats ORDER BY first_month
"""


def _percent(value: object) -> str:
    return "—" if pd.isna(value) else f"{float(value):.2%}"


def _chart(chart: alt.Chart) -> None:
    st.altair_chart(
        chart.properties(height=240).configure_view(stroke=None).configure_axis(
            gridColor="#e4e7ec", gridOpacity=0.6,
        ),
        width="stretch",
    )


def frequency() -> None:
    st.subheader("我们应该为哪些高频优质客户提供更好的服务和售后？")
    with st.spinner("正在统计高频客户贡献…"):
        data = q.read(FREQUENCY_SQL)
    if data.empty:
        st.info("全期没有可统计的购买客户。")
        return
    data = data.copy()
    data["目标范围"] = data["target_pct"].map(lambda n: f"前 {n}%")
    st.caption(
        f"{q.START} 至 {q.CUTOFF} · 全部渠道 · {int(data.iloc[0]['total_customers']):,} 名购买客户，"
        f"共购买 {int(data.iloc[0]['total_items']):,} 件。同一天买多件只算一个购买日。"
    )
    ranges = data["目标范围"].tolist()
    target = st.radio("按购买日数排名", ranges, index=ranges.index("前 10%") if "前 10%" in ranges else 0,
                      horizontal=True)
    position = ranges.index(target)
    group = data.iloc[position]
    st.info(
        f"全期至少在 **{int(group['min_days'])} 个不同日期** 购买的客户占 **{_percent(group['customer_share'])}**，"
        f"贡献了 **{_percent(group['item_share'])}** 的购买件数。\n\n"
        f"若按这一档提供更好的服务和售后，需覆盖 **{int(group['customers']):,} 人**。"
    )
    with st.container(horizontal=True, horizontal_alignment="distribute"):
        st.metric("最低购买日数", f"{int(group['min_days'])} 天", border=True)
        st.metric("实际覆盖客户", f"{int(group['customers']):,} 人", border=True)
        st.metric("客户占比", _percent(group["customer_share"]), border=True)
        st.metric("购买件数占比", _percent(group["item_share"]), border=True)

    st.caption("这里按购买频次识别优质客户。临界购买日数相同的客户全部纳入，实际占比可能高于目标。")
    st.subheader("调整服务覆盖档位，需要多覆盖多少人？")
    if len(data) > 1:
        upper = max(1, position)
        smaller, larger = data.iloc[upper - 1], data.iloc[upper]
        extra = int(larger["customers"]) - int(smaller["customers"])
        points = 100 * (larger["item_share"] - smaller["item_share"])
        st.write(
            f"从{smaller['目标范围']} 调整到{larger['目标范围']}，需多服务 **{extra:,} 人**，"
            f"覆盖的历史购买件数占比增加 **{points:.2f} 个百分点**。"
        )
    st.caption("三档人群相互包含。历史购买件数无法说明客户利润，也无法预测升级服务会带来多少新增购买。")
    compare = data.rename(columns={"customer_share": "客户占比", "item_share": "购买件数占比"}).melt(
        id_vars="目标范围", value_vars=["客户占比", "购买件数占比"], var_name="指标", value_name="占比",
    )
    _chart(alt.Chart(compare).mark_bar(cornerRadiusEnd=3).encode(
        x=alt.X("占比:Q", axis=alt.Axis(format=".0%"), title=None),
        y=alt.Y("目标范围:N", sort=data["目标范围"].tolist(), title=None),
        yOffset="指标:N",
        color=alt.Color("指标:N", title=None, scale=alt.Scale(
            domain=["客户占比", "购买件数占比"], range=["#4e7082", "#a51c3d"],
        ), legend=alt.Legend(orient="top")),
        tooltip=["目标范围:N", "指标:N", alt.Tooltip("占比:Q", format=".2%")],
    ))
    columns = {
        "目标范围": "目标范围", "min_days": "最低购买日数", "customers": "覆盖人数",
        "customer_share": "客户占比", "items": "购买件数", "item_share": "购买件数占比",
    }
    st.dataframe(
        data[list(columns)].rename(columns=columns), hide_index=True, width="stretch",
        column_config={name: st.column_config.NumberColumn(format="percent") for name in ("客户占比", "购买件数占比")},
    )


def comeback(show_heading: bool = True) -> None:
    last_start = q.CUTOFF - timedelta(days=180)
    if show_heading:
        st.subheader("对于可能流失的客户，是否采取发放优惠券等策略？")
    st.caption(
        f"首次观察购买日在 {q.START} 至 {last_start} 之间，后续均可跟踪满 180 天。"
        "首次观察购买指数据中第一次看到这位客户购买。"
    )
    with st.spinner("正在统计 90 天后的回购…"):
        data = q.read(COMEBACK_SQL, (last_start,))
    monthly = data.loc[data["first_month"].notna()].copy()
    if monthly.empty:
        st.info("没有可完整观察 180 天的客户。")
        return
    total = data.loc[data["first_month"].isna()].iloc[0]
    if total["inactive"]:
        st.info(
            f"前 90 天没有再次购买的 **{int(total['inactive']):,} 人** 中，"
            f"有 **{int(total['returned']):,} 人** 在第 91–180 天回流，占 **{_percent(total['return_rate'])}**。\n\n"
            "90 天未回购只能提示流失风险。可以先小范围随机分组，比较发券组与未发券组随后 90 天的回购率，"
            "再决定是否扩大发券范围。"
        )
    with st.container(horizontal=True, horizontal_alignment="distribute"):
        st.metric("可跟踪 180 天", f"{int(total['customers']):,} 人", border=True)
        st.metric("前 90 天未回购", f"{int(total['inactive']):,} 人", border=True)
        st.metric("其中后 90 天回购", f"{int(total['returned']):,} 人", border=True)
        st.metric("后 90 天回购率", _percent(total["return_rate"]), border=True)
    st.caption("回流率以第 1–90 天没再买的人为分母。数据中没有发券记录，无法区分自然回流和优惠券带来的回购。")
    st.subheader("按首次观察购买月份对比")
    st.caption(
        f"{q.START:%Y-%m} 从 {q.START.day} 日起，{last_start:%Y-%m} 只到 {last_start.day} 日。"
        "这两个月只覆盖部分日期。"
    )
    monthly["month"] = monthly["first_month"].map(lambda month: f"{month:%Y-%m}")
    monthly["return_rate"] = monthly["return_rate"].astype(float)
    if monthly["return_rate"].notna().any():
        _chart(alt.Chart(monthly).mark_bar(color="#a51c3d", cornerRadiusEnd=3).encode(
            x=alt.X("month:O", title=None, axis=alt.Axis(labelAngle=-45, labelOverlap=True)),
            y=alt.Y("return_rate:Q", title="后 90 天回购率", axis=alt.Axis(format=".0%")),
            tooltip=[
                alt.Tooltip("month:O", title="首次观察购买月"),
                alt.Tooltip("inactive:Q", title="前 90 天未回购人数", format=","),
                alt.Tooltip("returned:Q", title="其中后 90 天回购人数", format=","),
                alt.Tooltip("return_rate:Q", title="后 90 天回购率", format=".2%"),
            ],
        ))
    else:
        st.info("所有客户都在前 90 天回购，后 90 天回购率留空。")
    columns = {
        "month": "首次观察购买月", "customers": "可跟踪人数", "inactive": "前 90 天未回购人数",
        "returned": "其中后 90 天回购人数", "return_rate": "后 90 天回购率",
    }
    st.dataframe(
        monthly[list(columns)].rename(columns=columns), hide_index=True, width="stretch",
        column_config={"后 90 天回购率": st.column_config.NumberColumn(format="percent")},
    )
