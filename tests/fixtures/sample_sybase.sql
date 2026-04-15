-- sample_sybase.sql
-- Comprehensive Sybase T-SQL fixture for code-review-graph unit tests.
-- Contains: stored procs, function, trigger, table with columns, view,
-- cross-proc EXEC calls, a deliberately-broken proc to exercise fallback,
-- temp table usage, and dynamic SQL sentinels.

GO

-- -----------------------------------------------------------------------
-- Tables
-- -----------------------------------------------------------------------

CREATE TABLE dbo.users (
    user_id   INT          NOT NULL IDENTITY(1,1),
    username  VARCHAR(100) NOT NULL,
    email     VARCHAR(255) NOT NULL,
    status    TINYINT      NOT NULL DEFAULT 1,
    created_at DATETIME    NOT NULL DEFAULT getdate(),
    CONSTRAINT pk_users PRIMARY KEY (user_id)
)
GO

CREATE TABLE dbo.orders (
    order_id   INT          NOT NULL IDENTITY(1,1),
    user_id    INT          NOT NULL,
    amount     NUMERIC(10,2) NOT NULL,
    status     VARCHAR(20)  NOT NULL DEFAULT 'pending',
    created_at DATETIME     NOT NULL DEFAULT getdate(),
    CONSTRAINT pk_orders PRIMARY KEY (order_id)
)
GO

-- -----------------------------------------------------------------------
-- View
-- -----------------------------------------------------------------------

CREATE VIEW dbo.active_users AS
SELECT user_id, username, email
FROM dbo.users
WHERE status = 1
GO

-- -----------------------------------------------------------------------
-- Stored Procedures
-- -----------------------------------------------------------------------

CREATE PROCEDURE dbo.usp_GetUser
    @user_id INT
AS
BEGIN
    SELECT u.user_id, u.username, u.email, u.status
    FROM dbo.users u
    WHERE u.user_id = @user_id
END
GO

CREATE PROCEDURE dbo.usp_GetUserOrders
    @user_id INT
AS
BEGIN
    -- Join two tables; tests READS edges for both
    SELECT o.order_id, o.amount, o.status, u.username
    FROM dbo.orders o
    JOIN dbo.users u ON u.user_id = o.user_id
    WHERE o.user_id = @user_id
END
GO

CREATE PROCEDURE dbo.usp_CreateOrder
    @user_id INT,
    @amount  NUMERIC(10,2)
AS
BEGIN
    -- Validate user exists (cross-proc call)
    EXEC dbo.usp_GetUser @user_id = @user_id

    INSERT INTO dbo.orders (user_id, amount, status)
    VALUES (@user_id, @amount, 'pending')
END
GO

CREATE PROCEDURE dbo.usp_UpdateOrderStatus
    @order_id INT,
    @status   VARCHAR(20)
AS
BEGIN
    UPDATE dbo.orders
    SET status = @status
    WHERE order_id = @order_id
END
GO

CREATE PROCEDURE dbo.usp_DeleteUser
    @user_id INT
AS
BEGIN
    DELETE FROM dbo.orders WHERE user_id = @user_id
    DELETE FROM dbo.users  WHERE user_id = @user_id
END
GO

-- Proc with CTE and JOIN for testing column-level lineage
CREATE PROCEDURE dbo.usp_GetActiveUserOrders
    @min_amount NUMERIC(10,2)
AS
BEGIN
    WITH active AS (
        SELECT user_id, username
        FROM dbo.users
        WHERE status = 1
    )
    SELECT a.user_id, a.username, o.order_id, o.amount
    FROM active a
    JOIN dbo.orders o ON o.user_id = a.user_id
    WHERE o.amount >= @min_amount
END
GO

-- Proc using a temp table (should NOT emit READS/WRITES for #tmp)
CREATE PROCEDURE dbo.usp_TempTableProc
AS
BEGIN
    SELECT user_id, username INTO #tmp_users FROM dbo.users
    SELECT * FROM #tmp_users
    DROP TABLE #tmp_users
END
GO

-- Proc with dynamic SQL (should be tagged dynamic_sql=true)
CREATE PROCEDURE dbo.usp_DynamicSearch
    @table_name VARCHAR(100),
    @criteria   VARCHAR(500)
AS
BEGIN
    EXEC('SELECT * FROM ' + @table_name + ' WHERE ' + @criteria)
END
GO

-- -----------------------------------------------------------------------
-- Function
-- -----------------------------------------------------------------------

CREATE FUNCTION dbo.fn_GetUserEmail
    (@user_id INT)
RETURNS VARCHAR(255)
AS
BEGIN
    DECLARE @email VARCHAR(255)
    SELECT @email = email FROM dbo.users WHERE user_id = @user_id
    RETURN @email
END
GO

-- -----------------------------------------------------------------------
-- Trigger
-- -----------------------------------------------------------------------

CREATE TRIGGER dbo.trg_orders_audit
ON dbo.orders
AFTER INSERT, UPDATE
AS
BEGIN
    -- Reads from inserted virtual table, reads orders
    SELECT i.order_id, i.amount FROM inserted i
    JOIN dbo.orders o ON o.order_id = i.order_id
END
GO

-- -----------------------------------------------------------------------
-- Deliberately broken proc (exercises sqlglot fallback path)
-- Uses an IQ-specific / non-standard clause that sqlglot cannot parse
-- -----------------------------------------------------------------------

CREATE PROCEDURE dbo.usp_BrokenProc
    @id INT
AS
BEGIN
    -- This MERGE uses a non-standard Sybase IQ syntax fragment
    MERGE dbo.users AS target
    USING (SELECT @id AS user_id) AS src
    ON (target.user_id = src.user_id)
    WHEN NOT MATCHED BY TARGET AND SOME_NONSTANDARD_CLAUSE = 1 THEN
        INSERT (user_id) VALUES (src.user_id)
    ;
END
GO
