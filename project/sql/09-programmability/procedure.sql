/* ============================================================
   脚本：procedure.sql
   用途：第 10 周 —— 两个存储过程（销售统计 / 库存调整）
   依赖：09-programmability/function.sql（usp_sales_report 会调用 fn_sales_summary）
   阶段：第 10 周（存储过程与函数）
   作者：DiSod
   日期：2026-11-20
   幂等：是（CREATE OR ALTER）
   ============================================================ */
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

USE milktea_shop;
GO

/* ------------------------------------------------------------
   1. dbo.usp_sales_report —— 销售统计
   ------------------------------------------------------------
   为什么用存储过程而不是函数：
     它要返回**两个结果集**（汇总 + 商品明细），函数做不到；
     而且它要做参数校验并"明确报错"，这也是过程的职责。
   两个结果集：
     结果集 1：一行汇总（订单数 / 销售数量 / 销售金额 / 会员单数 / 客单价）
     结果集 2：商品明细（编号 / 名称 / 杯数 / 金额 / 金额占比）
   口径：pay_status='SUCCESS' 且 order_status<>'CANCELLED'（D 口径），
         日期是**闭区间**，含首尾两天。
   空区间：汇总仍返回一行 0，不报错 —— 让调用方拿到数字，不用判断 NULL。
   ------------------------------------------------------------ */
CREATE OR ALTER PROCEDURE dbo.usp_sales_report
    @start_date DATE,
    @end_date   DATE
AS
BEGIN
    SET NOCOUNT ON;

    /* 参数校验：三种非法输入直接抛，错误号固定，方便调用方识别 */
    IF @start_date IS NULL OR @end_date IS NULL
        THROW 51401, N'销售统计：起止日期不能为空。', 1;
    IF @start_date > @end_date
        THROW 51402, N'销售统计：开始日期不能晚于结束日期。', 1;
    IF DATEDIFF(DAY, @start_date, @end_date) > 366
        THROW 51403, N'销售统计：日期跨度不能超过 366 天（防止误查全库）。', 1;

    DECLARE @orders  INT           = 0,
            @amount  DECIMAL(12,2) = 0,
            @members INT           = 0,
            @cups    DECIMAL(12,3) = 0;

    /* 订单级指标：从订单头算，避免与明细 JOIN 后行数翻倍 */
    SELECT  @orders  = COUNT(*),
            @amount  = ISNULL(SUM(h.amount_paid), 0),
            @members = ISNULL(SUM(CASE WHEN h.member_id IS NOT NULL THEN 1 ELSE 0 END), 0)
    FROM    dbo.tbl_order_header AS h
    WHERE   h.pay_status   = 'SUCCESS'
      AND   h.order_status <> 'CANCELLED'
      AND   h.business_date >= @start_date
      AND   h.business_date <= @end_date;

    /* 杯数：从明细算，同样用 D 口径过滤 */
    SELECT  @cups = ISNULL(SUM(d.qty), 0)
    FROM    dbo.tbl_order_detail AS d
    JOIN    dbo.tbl_order_header AS h ON h.order_id = d.order_id
    WHERE   h.pay_status   = 'SUCCESS'
      AND   h.order_status <> 'CANCELLED'
      AND   h.business_date >= @start_date
      AND   h.business_date <= @end_date;

    /* 结果集 1：汇总（始终一行） */
    SELECT  @start_date                                              AS 开始日期,
            @end_date                                                AS 结束日期,
            @orders                                                  AS 订单数,
            @cups                                                    AS 销售数量,
            @amount                                                  AS 销售金额,
            @members                                                 AS 会员单数,
            CAST(CASE WHEN @orders = 0 THEN 0
                      ELSE @amount / @orders END AS DECIMAL(10,2))   AS 客单价;

    /* 明细不在这个过程里返回，交给表值函数：
         SELECT * FROM dbo.fn_sales_summary(@start_date, @end_date);
       理由有二：
         1) 过程管"汇总 + 报错 + 事务"，函数管"可复用的明细查询"，职责不混；
         2) 一个过程只返回一个结果集，调用方才能 INSERT ... EXEC 抓结果做断言。
           （返回两个结果集时 SQL Server 会直接报 213，实测过。）
    */
END;
GO

/* ------------------------------------------------------------
   2. dbo.usp_stock_adjust —— 库存调整
   ------------------------------------------------------------
   为什么用存储过程：它要**写数据**（改结存 + 记流水），而且必须
   "要么都成、要么都不成" —— 这正是事务该在数据库里做的原因。
   流水类型复用现有取值（不新增类型）：
     @delta > 0 → PURCHASE_IN（盘盈/手工入库）
     @delta < 0 → LOSS（盘亏/报损）
     两者都配 ref_type='MANUAL'，order_id 与 purchase_order_id 留空，
     这样 ck_stock_ledger_ref_consistency 才能通过。
   并发：读结存时加 UPDLOCK, ROWLOCK，防止两个人同时调整把数量算错。
   ------------------------------------------------------------ */
CREATE OR ALTER PROCEDURE dbo.usp_stock_adjust
    @ingredient_id INT,
    @delta         DECIMAL(12,3),      -- 正数入库、负数出库
    @reason        NVARCHAR(200),
    @operator_id   INT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;                 -- 出任何错都回滚，不留半条数据

    /* 参数校验：五个拒绝条件 */
    IF NOT EXISTS (SELECT 1 FROM dbo.tbl_ingredient WHERE ingredient_id = @ingredient_id)
        THROW 51411, N'库存调整：原料不存在。', 1;

    IF @delta IS NULL OR @delta = 0
        THROW 51412, N'库存调整：调整数量不能为空，也不能为 0。', 1;

    IF @reason IS NULL OR LTRIM(RTRIM(@reason)) = N''
        THROW 51413, N'库存调整：必须填写调整原因。', 1;

    IF LEN(@reason) > 200
        THROW 51414, N'库存调整：原因不能超过 200 个字。', 1;

    IF NOT EXISTS (SELECT 1 FROM dbo.tbl_employee WHERE employee_id = @operator_id)
        THROW 51416, N'库存调整：操作员不存在。', 1;

    DECLARE @before    DECIMAL(12,3),
            @after     DECIMAL(12,3),
            @ledger_id INT,
            @type      VARCHAR(20),
            @msg       NVARCHAR(400);

    SET @type = CASE WHEN @delta > 0 THEN 'PURCHASE_IN' ELSE 'LOSS' END;

    BEGIN TRY
        BEGIN TRANSACTION;

        /* 本次改结存由流水解释：告知审计触发器跳过（ISSUE-027 决策 1 · 方案 B） */
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = 1;

        /* 加锁读当前结存：并发下两个会话会排队，不会各读各的 */
        SELECT @before = i.qty_on_hand
        FROM   dbo.tbl_ingredient AS i WITH (UPDLOCK, ROWLOCK)
        WHERE  i.ingredient_id = @ingredient_id;

        SET @after = @before + @delta;

        /* 调整后不能为负：报错信息里带当前结存与调整量，方便定位 */
        IF @after < 0
        BEGIN
            SET @msg = N'库存调整：原料 ' + CAST(@ingredient_id AS NVARCHAR(10))
                     + N' 当前结存 ' + CAST(@before AS NVARCHAR(30))
                     + N'，调整量 ' + CAST(@delta AS NVARCHAR(30))
                     + N' 会变成负库存。';
            ROLLBACK TRANSACTION;
            THROW 51415, @msg, 1;
        END

        /* ① 改结存 */
        UPDATE dbo.tbl_ingredient
        SET    qty_on_hand = @after
        WHERE  ingredient_id = @ingredient_id;

        /* ② 记流水：qty 与 delta 同号，remark 存原因 */
        INSERT INTO dbo.tbl_stock_ledger
            (ingredient_id, ledger_type, qty, ref_type, order_id, purchase_order_id,
             operator_id, ledger_time, remark)
        VALUES
            (@ingredient_id, @type, @delta, 'MANUAL', NULL, NULL,
             @operator_id, SYSDATETIME(), @reason);

        SET @ledger_id = SCOPE_IDENTITY();

        COMMIT TRANSACTION;

        /* 清掉标记，避免污染同会话后续语句 */
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = NULL;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;

        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = NULL;
        THROW;                          -- 原样抛出，错误号不丢
    END CATCH

    /* 返回一行结果，调用方可以直接显示"调整前 → 调整后" */
    SELECT  @ingredient_id AS 原料编号,
            @before        AS 调整前结存,
            @delta         AS 调整量,
            @after         AS 调整后结存,
            @type          AS 流水类型,
            @ledger_id     AS 流水号;
END;
GO


/* ------------------------------------------------------------
   3. dbo.usp_daily_report —— 按日经营日报（第 10 周任务⑥ 整合用）
   ------------------------------------------------------------
   背景：第 10 周任务⑥ 要求"应用里已实现的要替换，页面层只调用"。
   店长台原来的日报表直接 SELECT vw_daily_business_summary，
   这里把同一口径搬进过程，应用改调本过程，视图仍保留给回归断言用。

   口径与视图 vw_daily_business_summary 逐列一致（迁移前做过对账）：
     - 订单数/完成/取消：**全部订单**（含取消单，看的是接单流量）
     - 杯数/毛销售/折扣/实收/会员单：只算 D 口径
       （pay_status='SUCCESS' 且 order_status<>'CANCELLED'）
   两者故意不同源：取消单是真实发生过的接单，只是没形成营收。
   ------------------------------------------------------------ */
CREATE OR ALTER PROCEDURE dbo.usp_daily_report
    @start_date DATE,
    @end_date   DATE
AS
BEGIN
    SET NOCOUNT ON;

    IF @start_date IS NULL OR @end_date IS NULL
        THROW 51421, N'日报：起止日期不能为空。', 1;

    IF @start_date > @end_date
        THROW 51422, N'日报：开始日期不能晚于结束日期。', 1;

    IF DATEDIFF(DAY, @start_date, @end_date) > 366
        THROW 51423, N'日报：查询跨度不能超过 366 天。', 1;

    SELECT  h.business_date                                                        AS 营业日,
            COUNT(h.order_id)                                                      AS 订单,
            SUM(CASE WHEN h.order_status = 'COMPLETED' THEN 1 ELSE 0 END)          AS 完成,
            SUM(CASE WHEN h.order_status = 'CANCELLED' THEN 1 ELSE 0 END)          AS 取消,
            ISNULL(SUM(CASE WHEN h.pay_status = 'SUCCESS' AND h.order_status <> 'CANCELLED'
                            THEN c.cup_count ELSE 0 END), 0)                       AS 杯数,
            ISNULL(SUM(CASE WHEN h.pay_status = 'SUCCESS' AND h.order_status <> 'CANCELLED'
                            THEN h.amount_due + h.discount_amount ELSE 0 END), 0)  AS 毛销售,
            ISNULL(SUM(CASE WHEN h.pay_status = 'SUCCESS' AND h.order_status <> 'CANCELLED'
                            THEN h.discount_amount ELSE 0 END), 0)                 AS 折扣,
            ISNULL(SUM(CASE WHEN h.pay_status = 'SUCCESS' AND h.order_status <> 'CANCELLED'
                            THEN h.amount_paid ELSE 0 END), 0)                     AS 实收,
            ISNULL(SUM(CASE WHEN h.member_id IS NOT NULL
                             AND h.pay_status = 'SUCCESS' AND h.order_status <> 'CANCELLED'
                            THEN 1 ELSE 0 END), 0)                                 AS 会员单
      FROM  dbo.tbl_order_header AS h
      LEFT JOIN (
            SELECT d.order_id, SUM(d.qty) AS cup_count
              FROM dbo.tbl_order_detail AS d
              JOIN dbo.tbl_order_header AS oh ON oh.order_id = d.order_id
             WHERE oh.business_date >= @start_date
               AND oh.business_date <= @end_date
               AND oh.pay_status = 'SUCCESS'
               AND oh.order_status <> 'CANCELLED'
             GROUP BY d.order_id
      ) AS c ON c.order_id = h.order_id
     WHERE  h.business_date >= @start_date
       AND  h.business_date <= @end_date
     GROUP BY h.business_date
     ORDER BY h.business_date DESC;
END;
GO

/* ------------------------------------------------------------
 * 4. dbo.usp_complete_order
 *    第 12 周「订单完成事务」：校验 → 推进到 COMPLETED（过程走主路径、触发器兜底）。
 *    校验四条（与 trg_order_header_state_guard 的 51523—51526 一一对应）：
 *      ① 至少一条明细 ② 每条 qty > 0 ③ amount_due = Σsubtotal − discount_amount
 *      ④ 该单已有 SALES_USE 扣料流水
 *    不校验「库存是否还够」：本库下单即扣，完成时再查会误判。
 *    返回：@result 输出一句人话；失败一律 THROW（51541—51548）。
 * ------------------------------------------------------------ */
CREATE OR ALTER PROCEDURE dbo.usp_complete_order
    @order_id INT,
    @result   NVARCHAR(200) = NULL OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    IF @order_id IS NULL
        THROW 51541, N'【完成事务】订单号不能为空。', 1;

    DECLARE @status VARCHAR(20), @due DECIMAL(10,2), @disc DECIMAL(10,2);
    DECLARE @lines INT, @bad_qty INT, @sum_sub DECIMAL(12,2), @flows INT;

    SELECT @status = h.order_status, @due = h.amount_due, @disc = h.discount_amount
      FROM dbo.tbl_order_header AS h
     WHERE h.order_id = @order_id;

    IF @status IS NULL
        THROW 51542, N'【完成事务】订单不存在。', 1;

    IF @status = 'COMPLETED'
    BEGIN
        SET @result = N'订单已是完成状态，无需重复完成。';
        RETURN;
    END;

    IF @status <> 'READY'
        THROW 51543, N'【完成事务】只有「待取餐（READY）」的订单可以完成。', 1;

    SELECT @lines   = COUNT(*),
           @bad_qty = ISNULL(SUM(CASE WHEN d.qty <= 0 THEN 1 ELSE 0 END), 0),
           @sum_sub = ISNULL(SUM(d.subtotal), 0)
      FROM dbo.tbl_order_detail AS d
     WHERE d.order_id = @order_id;

    IF @lines = 0
        THROW 51544, N'【完成事务】订单没有任何明细。', 1;
    IF @bad_qty > 0
        THROW 51545, N'【完成事务】订单存在数量非正的明细。', 1;
    IF @due <> @sum_sub - @disc
        THROW 51546, N'【完成事务】订单金额与明细合计对不上。', 1;

    SELECT @flows = COUNT(*)
      FROM dbo.tbl_stock_ledger AS l
     WHERE l.order_id = @order_id AND l.ledger_type = 'SALES_USE';

    IF @flows = 0
        THROW 51547, N'【完成事务】订单没有 SALES_USE 扣料流水。', 1;

    BEGIN TRANSACTION;

    UPDATE dbo.tbl_order_header
       SET order_status = 'COMPLETED',
           finish_time  = CASE
               WHEN pay_time IS NULL OR SYSDATETIME() >= pay_time THEN SYSDATETIME()
               ELSE pay_time
           END
     WHERE order_id = @order_id
       AND order_status = 'READY';

    IF @@ROWCOUNT = 0
    BEGIN
        ROLLBACK TRANSACTION;
        THROW 51548, N'【完成事务】订单状态已被其他会话改变，请刷新后重试。', 1;
    END;

    COMMIT TRANSACTION;

    SET @result = N'订单已完成。';
END;
GO

/* ------------------------------------------------------------
   5. dbo.usp_create_order —— 下单下沉存储过程（ISSUE-021/026 P-2）
   ------------------------------------------------------------
   设计要点：
     1) WITH EXECUTE AS OWNER：消除应用层以 dbo 直连写库的权限妥协，
        让 role_cashier / role_manager 仅凭 EXECUTE 权限即可原子完成跨
        订单域、库存域、积分域与券域的写入，且无法绕过过程直写流水表；
     2) 18 张表冻结线：用 SQL Server 原生 OPENJSON 解析 @items_json，
        不新增业务表或自定义表类型；
     3) 手动停卖边界（ISSUE-001）：库存保持单层结存、不分备料层；
        商品非 ON_SALE（51434）或任一配方/加料原料被手动沽清 is_sold_out=1
        （51443）时直接拦截，且本过程永不自动改写手动停卖标记；
     4) 并发与防死锁：严格遵循统一跨表锁序
        tbl_order_header -> tbl_coupon -> tbl_ingredient(按 ingredient_id 升序) -> tbl_member，
        原料逐行加 WITH (UPDLOCK, ROWLOCK)，杜绝 TOCTOU 超卖与 AB-BA 死锁；
     5) 筛选索引要求：建过程前显式开启 ANSI_NULLS ON / QUOTED_IDENTIFIER ON，
        否则写 tbl_order_header 会撞 uq_order_header_coupon（Msg 1934）。

   错误码分档（供应用层精确映射 HTTP 400 / 409）：
     51431  明细 JSON 为空、格式非法或行数不在 1..20
     51432  明细缺整数项或单行数量不在 1..20
     51433  规格选项类型无效（非 CUP / SUGAR / ICE）
     51434  所选商品或杯型当前不可售（下架或无该杯型配方）
     51435  加料无效、重复、份数不在 1..100 或已下架
     51436  散客单不能使用会员券
     51443  商品或原料已手动沽清（is_sold_out = 1），暂时无法制作
     51444  商品或原料结存不足（或原料配置缺失），暂时无法制作
     51445  优惠券不可用（非本人、已用或已过期）
     51446  订单未达到优惠券使用门槛
     51447  优惠券并发核销失败（已被占用或过期）
   ------------------------------------------------------------ */
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

CREATE OR ALTER PROCEDURE dbo.usp_create_order
    @member_id   INT           = NULL,
    @cashier_id  INT           = NULL,
    @coupon_id   INT           = NULL,
    @items_json  NVARCHAR(MAX)
WITH EXECUTE AS OWNER
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    /* 1. 快速参数与 JSON 结构校验（不开启事务） */
    IF @items_json IS NULL OR ISJSON(@items_json) <> 1 OR LEFT(LTRIM(@items_json), 1) <> N'['
        THROW 51431, N'订单明细不能为空或格式无效。', 1;

    IF @coupon_id IS NOT NULL AND @member_id IS NULL
        THROW 51436, N'散客单不能使用会员券。', 1;

    DECLARE @raw_lines TABLE (
        line_no       INT IDENTITY(1,1) PRIMARY KEY,
        raw_key       INT           NULL,
        elem_type     INT           NOT NULL,
        product_raw   NVARCHAR(50)  NULL,
        cup_raw       NVARCHAR(50)  NULL,
        sugar_raw     NVARCHAR(50)  NULL,
        ice_raw       NVARCHAR(50)  NULL,
        qty_raw       NVARCHAR(50)  NULL,
        toppings_json NVARCHAR(MAX) NULL
    );

    INSERT INTO @raw_lines
        (raw_key, elem_type, product_raw, cup_raw, sugar_raw, ice_raw, qty_raw, toppings_json)
    SELECT
        TRY_CAST(j.[key] AS INT),
        j.[type],
        JSON_VALUE(j.[value], '$.product_id'),
        JSON_VALUE(j.[value], '$.cup_spec_id'),
        JSON_VALUE(j.[value], '$.sugar_spec_id'),
        JSON_VALUE(j.[value], '$.ice_spec_id'),
        JSON_VALUE(j.[value], '$.qty'),
        JSON_QUERY(j.[value], '$.toppings')
    FROM OPENJSON(@items_json) AS j
    ORDER BY TRY_CAST(j.[key] AS INT);

    DECLARE @line_count INT;
    SELECT @line_count = COUNT(*) FROM @raw_lines;
    IF @line_count < 1 OR @line_count > 20
        THROW 51431, N'一张订单商品种类数需在 1—20 之间。', 1;

    IF EXISTS (
        SELECT 1
          FROM @raw_lines
         WHERE elem_type <> 5
            OR TRY_CAST(product_raw AS INT) IS NULL
            OR TRY_CAST(cup_raw     AS INT) IS NULL
            OR TRY_CAST(sugar_raw   AS INT) IS NULL
            OR TRY_CAST(ice_raw     AS INT) IS NULL
            OR TRY_CAST(qty_raw     AS INT) IS NULL
            OR TRY_CAST(qty_raw     AS INT) < 1
            OR TRY_CAST(qty_raw     AS INT) > 20
    )
        THROW 51432, N'商品选项不完整或每行数量不在 1—20 之间。', 1;

    DECLARE @lines TABLE (
        line_no                INT           PRIMARY KEY,
        product_id             INT           NOT NULL,
        cup_spec_id            INT           NOT NULL,
        sugar_spec_id          INT           NOT NULL,
        ice_spec_id            INT           NOT NULL,
        qty                    INT           NOT NULL,
        product_name           NVARCHAR(100) NULL,
        unit_price             DECIMAL(10,2) NULL,
        theor_makeable_cups    INT           NULL,
        is_ingredient_sold_out INT           NULL,
        extra_total            DECIMAL(10,2) NOT NULL DEFAULT 0.00,
        subtotal               DECIMAL(10,2) NOT NULL DEFAULT 0.00
    );

    INSERT INTO @lines (line_no, product_id, cup_spec_id, sugar_spec_id, ice_spec_id, qty)
    SELECT
        line_no,
        CAST(product_raw AS INT),
        CAST(cup_raw     AS INT),
        CAST(sugar_raw   AS INT),
        CAST(ice_raw     AS INT),
        CAST(qty_raw     AS INT)
    FROM @raw_lines;

    /* 校验加料数组结构并拆表 */
    IF EXISTS (
        SELECT 1
          FROM @raw_lines
         WHERE toppings_json IS NOT NULL
           AND LEFT(LTRIM(toppings_json), 1) <> N'['
    )
        THROW 51435, N'加料选项无效，请重新选择。', 1;

    DECLARE @raw_toppings TABLE (
        line_no    INT          NOT NULL,
        elem_type  INT          NOT NULL,
        tid_raw    NVARCHAR(50) NULL,
        qty_exists BIT          NOT NULL,
        qty_raw    NVARCHAR(50) NULL
    );

    INSERT INTO @raw_toppings (line_no, elem_type, tid_raw, qty_exists, qty_raw)
    SELECT
        rl.line_no,
        tj.[type],
        JSON_VALUE(tj.[value], '$.topping_id'),
        CASE WHEN EXISTS (SELECT 1 FROM OPENJSON(tj.[value]) WHERE [key] = N'qty') THEN 1 ELSE 0 END,
        JSON_VALUE(tj.[value], '$.qty')
    FROM @raw_lines AS rl
    CROSS APPLY OPENJSON(rl.toppings_json) AS tj
    WHERE rl.toppings_json IS NOT NULL;

    IF EXISTS (
        SELECT 1
          FROM @raw_toppings
         WHERE elem_type <> 5
            OR TRY_CAST(tid_raw AS INT) IS NULL
            OR (qty_exists = 1 AND (TRY_CAST(qty_raw AS INT) IS NULL
                                    OR TRY_CAST(qty_raw AS INT) < 1
                                    OR TRY_CAST(qty_raw AS INT) > 100))
    )
        THROW 51435, N'加料选项无效或份数不合法，请重新选择。', 1;

    DECLARE @line_toppings TABLE (
        line_no          INT           NOT NULL,
        topping_id       INT           NOT NULL,
        qty              INT           NOT NULL,
        unit_extra_price DECIMAL(10,2) NULL,
        ingredient_id    INT           NULL,
        qty_per_serving  DECIMAL(12,3) NULL
    );

    INSERT INTO @line_toppings (line_no, topping_id, qty)
    SELECT
        line_no,
        CAST(tid_raw AS INT),
        CASE WHEN qty_exists = 1 THEN CAST(qty_raw AS INT) ELSE 1 END
    FROM @raw_toppings;

    IF EXISTS (
        SELECT 1
          FROM @line_toppings
         GROUP BY line_no, topping_id
        HAVING COUNT(*) > 1
    )
        THROW 51435, N'同一饮品不能重复添加相同加料。', 1;

    /* 2. 事务内统一校验、统一锁序落库 */
    DECLARE @business_date   DATE;
    DECLARE @next_seq        INT;
    DECLARE @next_pickup     INT;
    DECLARE @order_no        VARCHAR(30);
    DECLARE @order_id        INT;
    DECLARE @gross_amount    DECIMAL(10,2);
    DECLARE @discount        DECIMAL(10,2);
    DECLARE @amount_due      DECIMAL(10,2);
    DECLARE @amount_paid     DECIMAL(10,2);
    DECLARE @earned_points   INT = 0;
    DECLARE @min_order_amt   DECIMAL(10,2);
    DECLARE @err_name        NVARCHAR(100);
    DECLARE @err_msg         NVARCHAR(400);
    DECLARE @prev_skip_audit SQL_VARIANT = SESSION_CONTEXT(N'skip_qty_audit');

    DECLARE @need TABLE (
        ingredient_id INT           PRIMARY KEY,
        required_qty  DECIMAL(12,3) NOT NULL
    );

    BEGIN TRY
        BEGIN TRANSACTION;

        /* 本次改结存由流水解释：告知审计触发器跳过（ISSUE-027 决策 1 · 方案 B） */
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = 1;

        SET @business_date = CAST(SYSDATETIME() AS DATE);

        /* 2.1 校验规格类型（CUP / SUGAR / ICE） */
        IF EXISTS (
            SELECT 1
              FROM @lines AS l
              LEFT JOIN dbo.tbl_spec_option AS sc ON sc.spec_option_id = l.cup_spec_id
              LEFT JOIN dbo.tbl_spec_option AS ss ON ss.spec_option_id = l.sugar_spec_id
              LEFT JOIN dbo.tbl_spec_option AS si ON si.spec_option_id = l.ice_spec_id
             WHERE ISNULL(sc.spec_type, '') <> 'CUP'
                OR ISNULL(ss.spec_type, '') <> 'SUGAR'
                OR ISNULL(si.spec_type, '') <> 'ICE'
        )
            THROW 51433, N'商品规格选项无效，请重新选择。', 1;

        /* 2.2 校验加料在售并回填单价与原料耗用 */
        UPDATE lt
           SET lt.unit_extra_price = t.extra_price,
               lt.ingredient_id    = t.ingredient_id,
               lt.qty_per_serving  = t.qty_per_serving
          FROM @line_toppings AS lt
          INNER JOIN dbo.tbl_topping AS t
                  ON t.topping_id = lt.topping_id
                 AND t.is_active  = 1;

        IF EXISTS (SELECT 1 FROM @line_toppings WHERE unit_extra_price IS NULL)
            THROW 51435, N'加料已下架或不存在，请重新选择。', 1;

        /* 2.3 校验商品在售、杯型定价与商品级手动沽清状态 */
        UPDATE l
           SET l.product_name           = v.product_name,
               l.unit_price             = v.selling_price,
               l.theor_makeable_cups    = v.theor_makeable_cups,
               l.is_ingredient_sold_out = v.is_ingredient_sold_out
          FROM @lines AS l
          INNER JOIN dbo.vw_product_stock_availability AS v
                  ON v.product_id     = l.product_id
                 AND v.cup_spec_id    = l.cup_spec_id
                 AND v.product_status = 'ON_SALE';

        IF EXISTS (SELECT 1 FROM @lines WHERE unit_price IS NULL)
            THROW 51434, N'所选商品或杯型当前不可售。', 1;

        SELECT TOP (1) @err_name = product_name
          FROM @lines
         WHERE is_ingredient_sold_out = 1
         ORDER BY line_no;
        IF @err_name IS NOT NULL
        BEGIN
            SET @err_msg = N'「' + @err_name + N'」已沽清，暂时无法制作。';
            THROW 51443, @err_msg, 1;
        END;

        UPDATE l
           SET l.extra_total = ISNULL(tp.extra_sum, 0.00),
               l.subtotal    = CAST(l.unit_price * l.qty + ISNULL(tp.extra_sum, 0.00) AS DECIMAL(10,2))
          FROM @lines AS l
          LEFT JOIN (
              SELECT line_no, SUM(unit_extra_price * qty) AS extra_sum
                FROM @line_toppings
               GROUP BY line_no
          ) AS tp ON tp.line_no = l.line_no;

        SELECT @gross_amount = ISNULL(SUM(subtotal), 0.00) FROM @lines;

        /* 2.4 汇总全单配方（含糖度无关 NULL 行）+ 加料原料需求 */
        INSERT INTO @need (ingredient_id, required_qty)
        SELECT
            src.ingredient_id,
            CAST(SUM(src.req_qty) AS DECIMAL(12,3))
        FROM (
            SELECT r.ingredient_id, CAST(r.qty * l.qty AS DECIMAL(12,3)) AS req_qty
              FROM @lines AS l
              INNER JOIN dbo.tbl_recipe AS r
                      ON r.product_id  = l.product_id
                     AND r.cup_spec_id = l.cup_spec_id
                     AND (r.sugar_spec_id = l.sugar_spec_id OR r.sugar_spec_id IS NULL)
            UNION ALL
            SELECT lt.ingredient_id, CAST(lt.qty_per_serving * lt.qty AS DECIMAL(12,3)) AS req_qty
              FROM @line_toppings AS lt
        ) AS src
        GROUP BY src.ingredient_id;

        IF NOT EXISTS (SELECT 1 FROM @need)
            THROW 51444, N'所需原料配置缺失，暂时无法制作。', 1;

        /* 2.5 统一跨表锁序 ①：锁定当日订单号序列（tbl_order_header） */
        SELECT
            @next_seq    = ISNULL(MAX(TRY_CAST(RIGHT(order_no, 4) AS INT)), 0) + 1,
            @next_pickup = ISNULL(MAX(pickup_no), 0) + 1
          FROM dbo.tbl_order_header WITH (UPDLOCK, HOLDLOCK)
         WHERE business_date = @business_date;

        SET @order_no = CONVERT(CHAR(8), @business_date, 112)
                        + '-' + RIGHT('0000' + CAST(@next_seq AS VARCHAR(10)), 4);

        /* 2.6 统一跨表锁序 ②：锁定并校验优惠券（tbl_coupon） */
        IF @coupon_id IS NOT NULL
        BEGIN
            SELECT @min_order_amt = t.min_order_amount
              FROM dbo.tbl_coupon AS c WITH (UPDLOCK, ROWLOCK)
              INNER JOIN dbo.tbl_coupon_template AS t
                      ON t.template_id = c.template_id
             WHERE c.coupon_id = @coupon_id
               AND c.member_id = @member_id
               AND c.status    = 'UNUSED'
               AND t.is_active = 1
               AND SYSDATETIME() BETWEEN c.valid_from AND c.valid_to;

            IF @@ROWCOUNT = 0
                THROW 51445, N'这张券不可用（可能已被用掉或已过期）。', 1;

            IF @gross_amount < @min_order_amt
            BEGIN
                SET @err_msg = N'这张券需要满 ' + CAST(@min_order_amt AS NVARCHAR(20))
                             + N' 元才能用，当前是 ' + CAST(@gross_amount AS NVARCHAR(20)) + N' 元。';
                THROW 51446, @err_msg, 1;
            END;
        END;

        SET @discount    = ISNULL(CAST(dbo.fn_discount_amount(@member_id, @gross_amount, @coupon_id) AS DECIMAL(10,2)), 0.00);
        SET @amount_due  = @gross_amount - @discount;
        SET @amount_paid = @amount_due;

        /* 2.7 统一跨表锁序 ③：按 ingredient_id 严格升序加 UPDLOCK, ROWLOCK
               并校验手动停卖（is_sold_out=1）与结存充足 */
        DECLARE @cur_ing_id INT = 0;
        DECLARE @cur_req    DECIMAL(12,3);
        DECLARE @on_hand    DECIMAL(12,3);
        DECLARE @sold_out   BIT;
        DECLARE @ing_name   NVARCHAR(100);

        WHILE 1 = 1
        BEGIN
            SELECT TOP (1)
                   @cur_ing_id = ingredient_id,
                   @cur_req    = required_qty
              FROM @need
             WHERE ingredient_id > @cur_ing_id
             ORDER BY ingredient_id ASC;

            IF @@ROWCOUNT = 0
                BREAK;

            SELECT
                @on_hand  = qty_on_hand,
                @sold_out = is_sold_out,
                @ing_name = ingredient_name
              FROM dbo.tbl_ingredient WITH (UPDLOCK, ROWLOCK)
             WHERE ingredient_id = @cur_ing_id;

            IF @@ROWCOUNT = 0
                THROW 51444, N'所需原料配置缺失，暂时无法制作。', 1;

            IF @sold_out = 1
            BEGIN
                SET @err_msg = N'「' + @ing_name + N'」已沽清，暂时无法制作。';
                THROW 51443, @err_msg, 1;
            END;

            IF @on_hand < @cur_req
            BEGIN
                SET @err_msg = N'「' + @ing_name + N'」库存不足，暂时无法制作。';
                THROW 51444, @err_msg, 1;
            END;
        END;

        /* 2.8 写订单头 */
        INSERT INTO dbo.tbl_order_header
            (order_no, business_date, pickup_no, member_id, coupon_id,
             discount_amount, amount_due, amount_paid, pay_method, pay_status,
             order_status, order_time, cashier_id)
        VALUES
            (@order_no, @business_date, @next_pickup, @member_id, @coupon_id,
             @discount, @amount_due, @amount_paid, 'WECHAT', 'SUCCESS',
             'PENDING', SYSDATETIME(), ISNULL(@cashier_id, 2));

        SET @order_id = SCOPE_IDENTITY();

        /* 2.9 逐行写订单明细与加料明细 */
        DECLARE @cur_line  INT = 1;
        DECLARE @detail_id INT;

        WHILE @cur_line <= @line_count
        BEGIN
            INSERT INTO dbo.tbl_order_detail
                (order_id, line_no, product_id, qty, unit_price,
                 cup_spec_id, sugar_spec_id, ice_spec_id, subtotal)
            SELECT
                @order_id, line_no, product_id, qty, unit_price,
                cup_spec_id, sugar_spec_id, ice_spec_id, subtotal
              FROM @lines
             WHERE line_no = @cur_line;

            SET @detail_id = SCOPE_IDENTITY();

            INSERT INTO dbo.tbl_order_detail_topping
                (order_detail_id, topping_id, qty, unit_extra_price)
            SELECT
                @detail_id, topping_id, qty, unit_extra_price
              FROM @line_toppings
             WHERE line_no = @cur_line;

            SET @cur_line = @cur_line + 1;
        END;

        /* 2.10 按升序扣减原料结存并写 SALES_USE 台账 */
        SET @cur_ing_id = 0;
        WHILE 1 = 1
        BEGIN
            SELECT TOP (1)
                   @cur_ing_id = ingredient_id,
                   @cur_req    = required_qty
              FROM @need
             WHERE ingredient_id > @cur_ing_id
             ORDER BY ingredient_id ASC;

            IF @@ROWCOUNT = 0
                BREAK;

            UPDATE dbo.tbl_ingredient
               SET qty_on_hand = qty_on_hand - @cur_req
             WHERE ingredient_id = @cur_ing_id;

            INSERT INTO dbo.tbl_stock_ledger
                (ingredient_id, ledger_type, qty, ref_type, order_id,
                 purchase_order_id, operator_id, ledger_time, remark)
            VALUES
                (@cur_ing_id, 'SALES_USE', -@cur_req, 'ORDER', @order_id,
                 NULL, NULL, SYSDATETIME(), N'网单销售耗用');
        END;

        /* 2.11 统一跨表锁序 ④：会员积分入账（tbl_member + tbl_points_ledger） */
        IF @member_id IS NOT NULL
        BEGIN
            SET @earned_points = CAST(FLOOR(@amount_paid) AS INT);
            IF @earned_points > 0
            BEGIN
                UPDATE dbo.tbl_member WITH (UPDLOCK, ROWLOCK)
                   SET points_balance = points_balance + @earned_points
                 WHERE member_id = @member_id;

                INSERT INTO dbo.tbl_points_ledger
                    (member_id, point_type, point_change, order_id, change_time)
                VALUES
                    (@member_id, 'EARN', @earned_points, @order_id, SYSDATETIME());
            END;
        END;

        /* 2.12 核销优惠券（并发双保险） */
        IF @coupon_id IS NOT NULL
        BEGIN
            UPDATE dbo.tbl_coupon
               SET status    = 'USED',
                   used_time = SYSDATETIME()
             WHERE coupon_id = @coupon_id
               AND member_id = @member_id
               AND status    = 'UNUSED'
               AND SYSDATETIME() BETWEEN valid_from AND valid_to;

            IF @@ROWCOUNT <> 1
                THROW 51447, N'这张券刚刚被用掉或已过期，请换一张再提交。', 1;
        END;

        COMMIT TRANSACTION;

        /* 恢复调用前标记，避免覆盖外层设置或污染同会话后续语句 */
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = @prev_skip_audit;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = @prev_skip_audit;
        THROW;
    END CATCH;

    /* 单结果集返回（与原 ordering.place_order 返回字典字段一一对应） */
    SELECT
        @order_id      AS order_id,
        @order_no      AS order_no,
        @next_pickup   AS pickup_no,
        @amount_paid   AS amount_paid,
        @earned_points AS earned_points,
        @line_count    AS lines,
        @discount      AS discount,
        @coupon_id     AS coupon_id;
END;
GO


/* ------------------------------------------------------------
   6. dbo.usp_cancel_order —— 取消待制作订单（ISSUE-021/026 P-2）
   ------------------------------------------------------------
   设计要点：
     1) WITH EXECUTE AS OWNER：role_cashier / role_maker / role_manager
        仅凭 EXECUTE 权限即可原子取消 PENDING 订单，完成退券、回冲库存
        与扣回积分；
     2) 与 usp_create_order 保持完全一致的跨表锁序：
        tbl_order_header -> tbl_coupon -> tbl_ingredient(升序) -> tbl_member，
        即使高并发下同时下单与取消也不构成环路死锁；
     3) 退券只置 tbl_coupon 为 UNUSED/NULL，保留订单头 coupon_id 供审计
        （过滤唯一索引 uq_order_header_coupon 已排除 CANCELLED）。

   错误码分档（供应用层精确映射 HTTP 403 / 404 / 409）：
     51441  订单不存在（404）
     51442  这张单不属于当前会员（403）
     51448  仅「待制作（PENDING）」订单可取消，或状态已被改变（409）
     51449  当前会员积分余额不足以扣回本单积分（409）
   ------------------------------------------------------------ */
SET ANSI_NULLS ON;
SET QUOTED_IDENTIFIER ON;
GO

CREATE OR ALTER PROCEDURE dbo.usp_cancel_order
    @order_id  INT,
    @member_id INT = NULL
WITH EXECUTE AS OWNER
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE @owner_id             INT;
    DECLARE @order_status         VARCHAR(20);
    DECLARE @coupon_id            INT;
    DECLARE @order_no             VARCHAR(30);
    DECLARE @coupon_released      BIT = 0;
    DECLARE @restored_ingredients INT = 0;
    DECLARE @points_revoked       INT = 0;
    DECLARE @earned               INT = 0;
    DECLARE @cur_points           INT = 0;
    DECLARE @err_msg              NVARCHAR(400);
    DECLARE @prev_skip_audit      SQL_VARIANT = SESSION_CONTEXT(N'skip_qty_audit');

    DECLARE @moves TABLE (
        ingredient_id INT           PRIMARY KEY,
        restore_qty   DECIMAL(12,3) NOT NULL
    );

    BEGIN TRY
        BEGIN TRANSACTION;

        /* 本次改结存由流水解释：告知审计触发器跳过（ISSUE-027 决策 1 · 方案 B） */
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = 1;

        /* 1. 统一锁序 ①：锁定订单头并校验存在/状态/归属 */
        SELECT
            @owner_id     = member_id,
            @order_status = order_status,
            @coupon_id    = coupon_id,
            @order_no     = order_no
          FROM dbo.tbl_order_header WITH (UPDLOCK, ROWLOCK)
         WHERE order_id = @order_id;

        IF @@ROWCOUNT = 0
            THROW 51441, N'订单不存在。', 1;

        IF @member_id IS NOT NULL AND (@owner_id IS NULL OR @owner_id <> @member_id)
            THROW 51442, N'这张单不属于当前会员。', 1;

        IF @order_status <> 'PENDING'
        BEGIN
            SET @err_msg = N'只有「待制作」的订单可以取消，这张单现在是「'
                         + CASE @order_status
                               WHEN 'MAKING'    THEN N'制作中'
                               WHEN 'READY'     THEN N'待取餐'
                               WHEN 'COMPLETED' THEN N'已完成'
                               WHEN 'CANCELLED' THEN N'已取消'
                               ELSE @order_status
                           END + N'」。';
            THROW 51448, @err_msg, 1;
        END;

        UPDATE dbo.tbl_order_header
           SET order_status = 'CANCELLED'
         WHERE order_id     = @order_id
           AND order_status = 'PENDING';

        IF @@ROWCOUNT <> 1
            THROW 51448, N'订单状态已被其他操作改变，请刷新后重试。', 1;

        /* 2. 统一锁序 ②：退券（保留订单头 coupon_id 供审计） */
        IF @coupon_id IS NOT NULL
        BEGIN
            UPDATE dbo.tbl_coupon WITH (UPDLOCK, ROWLOCK)
               SET status    = 'UNUSED',
                   used_time = NULL
             WHERE coupon_id = @coupon_id
               AND status    = 'USED';

            SET @coupon_released = CASE WHEN @@ROWCOUNT = 1 THEN 1 ELSE 0 END;
        END;

        /* 3. 统一锁序 ③：按 ingredient_id 升序加 UPDLOCK, ROWLOCK 回冲库存并写 CANCEL_BACK */
        INSERT INTO @moves (ingredient_id, restore_qty)
        SELECT
            ingredient_id,
            CAST(SUM(-qty) AS DECIMAL(12,3))
          FROM dbo.tbl_stock_ledger
         WHERE order_id    = @order_id
           AND ledger_type = 'SALES_USE'
         GROUP BY ingredient_id;

        DECLARE @cur_ing_id  INT = 0;
        DECLARE @restore_qty DECIMAL(12,3);

        WHILE 1 = 1
        BEGIN
            SELECT TOP (1)
                   @cur_ing_id  = ingredient_id,
                   @restore_qty = restore_qty
              FROM @moves
             WHERE ingredient_id > @cur_ing_id
             ORDER BY ingredient_id ASC;

            IF @@ROWCOUNT = 0
                BREAK;

            UPDATE dbo.tbl_ingredient WITH (UPDLOCK, ROWLOCK)
               SET qty_on_hand = qty_on_hand + @restore_qty
             WHERE ingredient_id = @cur_ing_id;

            INSERT INTO dbo.tbl_stock_ledger
                (ingredient_id, ledger_type, qty, ref_type, order_id,
                 purchase_order_id, operator_id, ledger_time, remark)
            VALUES
                (@cur_ing_id, 'CANCEL_BACK', @restore_qty, 'ORDER', @order_id,
                 NULL, NULL, SYSDATETIME(), N'订单取消回冲');

            SET @restored_ingredients = @restored_ingredients + 1;
        END;

        /* 4. 统一锁序 ④：校验会员积分余额并写 REVOKE 扣回 */
        SELECT @earned = ISNULL(SUM(point_change), 0)
          FROM dbo.tbl_points_ledger
         WHERE order_id   = @order_id
           AND point_type = 'EARN';

        IF @owner_id IS NOT NULL AND @earned > 0
        BEGIN
            SELECT @cur_points = ISNULL(points_balance, 0)
              FROM dbo.tbl_member WITH (UPDLOCK, ROWLOCK)
             WHERE member_id = @owner_id;

            IF @cur_points < @earned
            BEGIN
                SET @err_msg = N'当前会员积分余额不足以扣回本单积分（余额 '
                             + CAST(@cur_points AS NVARCHAR(20)) + N'，需扣回 '
                             + CAST(@earned AS NVARCHAR(20)) + N'），无法自助取消，请联系店长处理。';
                THROW 51449, @err_msg, 1;
            END;

            INSERT INTO dbo.tbl_points_ledger
                (member_id, point_type, point_change, order_id, change_time)
            VALUES
                (@owner_id, 'REVOKE', -@earned, @order_id, SYSDATETIME());

            UPDATE dbo.tbl_member
               SET points_balance = points_balance - @earned
             WHERE member_id = @owner_id;

            SET @points_revoked = @earned;
        END;

        COMMIT TRANSACTION;

        /* 恢复调用前标记，避免覆盖外层设置或污染同会话后续语句 */
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = @prev_skip_audit;
    END TRY
    BEGIN CATCH
        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;
        EXEC sys.sp_set_session_context @key = N'skip_qty_audit', @value = @prev_skip_audit;
        THROW;
    END CATCH;

    /* 单结果集返回（与原 ordering.cancel_order 返回字典字段一一对应） */
    SELECT
        @order_id             AS order_id,
        @order_no             AS order_no,
        @restored_ingredients AS restored_ingredients,
        @points_revoked       AS points_revoked,
        @coupon_released      AS coupon_released;
END;
GO

PRINT N'【过程】六个存储过程已创建/更新：usp_sales_report、usp_stock_adjust、usp_daily_report、usp_complete_order、usp_create_order、usp_cancel_order';
GO
