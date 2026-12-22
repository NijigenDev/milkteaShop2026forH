"""经营报表类的只读查询（店长工作台用）。

第 10 周任务⑥：这里的统计改由**数据库对象**提供，应用只负责调用。
  - 按日日报 → ``dbo.usp_daily_report``（存储过程，9 列与 vw_daily_business_summary 一致）
  - 区间汇总 → ``dbo.usp_sales_report``（存储过程，6 列）
  - 商品排行 → ``dbo.fn_sales_summary``（内联表值函数，可在 SELECT 里直接 JOIN）

放在 dao 而不是 service：``test_layering.py`` 的断言是「service 与 web 里不许出现
内联 SQL」，这条规矩的作用是让"唯一能连库、唯一写 SQL 的地方"真的只有一个。
"""


def _latest_window(s, days: int):
    """最近 ``days`` 个「有订单的营业日」的起止日期。

    为什么不用"今天往前推 7 天"：种子数据截到 2026-09-23，演示单落在别的日子，
    按今天推会划出一段空窗口，店长台会变成空表。这里仍沿用 v1.0 的口径 ——
    "最近 N 个有订单的日子"，只是把取窗口这一步也搬到过程外、用基表算。
    """
    row = s.query_one(
        "SELECT MIN(d.business_date), MAX(d.business_date) "
        "  FROM (SELECT TOP (?) business_date "
        "          FROM tbl_order_header "
        "         GROUP BY business_date "
        "         ORDER BY business_date DESC) AS d",
        (days,),
    )
    return (row[0], row[1]) if row else (None, None)


def latest_window(s, days: int = 7):
    """对外暴露的活跃营业日窗口查询，供业务层一次解析后复用到多张报表。"""
    return _latest_window(s, days)


def daily_summary(s, days: int = 7, start_date=None, end_date=None) -> list:
    """按日经营日报：调用 ``dbo.usp_daily_report``。

    返回列与视图一致（9 列）：营业日 / 订单 / 完成 / 取消 / 杯数 /
    毛销售 / 折扣 / 实收 / 会员单。日期倒序，模板按下标取用。
    """
    if start_date is None or end_date is None:
        start_date, end_date = _latest_window(s, days)
    if start_date is None or end_date is None:
        return []
    return s.query("EXEC dbo.usp_daily_report ?, ?", (start_date, end_date))


def sales_report(s, start_date, end_date) -> list:
    """区间汇总（一行 6 列）：订单数 / 销售数量 / 销售金额 / 会员单 / 客单价 …"""
    return s.query("EXEC dbo.usp_sales_report ?, ?", (start_date, end_date))


def sales_summary(s, days: int = 7, start_date=None, end_date=None) -> list:
    """最近 ``days`` 个营业日的区间汇总（一行）：起 / 止 / 订单数 / 杯数 /
    销售金额 / 会员单 / 客单价 —— 店长台顶部那张四格卡就用它。"""
    if start_date is None or end_date is None:
        start_date, end_date = _latest_window(s, days)
    if start_date is None or end_date is None:
        return []
    return sales_report(s, start_date, end_date)


def product_sales(s, limit: int = 10, start_date=None, end_date=None, days: int = 7) -> list:
    """商品销量 Top N：数据来自内联表值函数 ``dbo.fn_sales_summary``。

    函数内部已按 D 口径（``pay_status='SUCCESS'`` 且非取消单）过滤、含加料费；
    这里只做排序与截断，不再自己写一遍聚合。未显式传入起止日期时默认取最近
    ``days`` 个有订单的营业日，避免全表扫历史最值。
    """
    if start_date is None or end_date is None:
        start_date, end_date = _latest_window(s, days)
    if start_date is None or end_date is None:
        return []
    return s.query(
        "SELECT TOP (?) product_id, product_name, qty AS cups, "
        "       CAST(amount AS DECIMAL(10, 2)) AS sales_amount "
        "  FROM dbo.fn_sales_summary(?, ?) "
        " ORDER BY qty DESC, product_id",
        (limit, start_date, end_date),
    )
