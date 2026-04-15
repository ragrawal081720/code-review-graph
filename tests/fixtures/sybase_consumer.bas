' sybase_consumer.bas - fixture for consumer scanner tests (VBA)

Sub GetUserData(userId As Integer)
    ' Matches: dbo.usp_GetUser
    Dim sql As String
    sql = "EXEC dbo.usp_GetUser @user_id = " & userId
    ExecuteSQL sql
End Sub

Sub CreateNewOrder(userId As Integer, amount As Double)
    ' Matches: dbo.usp_CreateOrder
    Dim sql As String
    sql = "EXEC dbo.usp_CreateOrder @user_id = " & userId & ", @amount = " & amount
    ExecuteSQL sql
End Sub

Sub DeleteUserRecord(userId As Integer)
    ' Matches: usp_DeleteUser (bare name)
    Dim procName As String
    procName = "usp_DeleteUser"
    ExecuteStoredProc procName, userId
End Sub

Sub NoMatchSub()
    ' No proc reference
    Dim msg As String
    msg = "Hello World"
    Dim status As String
    status = "active"
End Sub

Private Sub ExecuteSQL(sql As String)
    ' implementation omitted
End Sub

Private Sub ExecuteStoredProc(name As String, ParamArray args())
    ' implementation omitted
End Sub
