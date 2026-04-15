// sybase_consumer.cs - fixture for consumer scanner tests

using System.Data;
using System.Data.SqlClient;

public class UserRepository
{
    private readonly string _connString;

    public UserRepository(string connString)
    {
        _connString = connString;
    }

    public DataTable GetUser(int userId)
    {
        // Matches: dbo.usp_GetUser
        using var conn = new SqlConnection(_connString);
        using var cmd = new SqlCommand("dbo.usp_GetUser", conn);
        cmd.CommandType = CommandType.StoredProcedure;
        cmd.Parameters.AddWithValue("@user_id", userId);
        var adapter = new SqlDataAdapter(cmd);
        var dt = new DataTable();
        adapter.Fill(dt);
        return dt;
    }

    public void DeleteUser(int userId)
    {
        // Matches: usp_DeleteUser
        using var conn = new SqlConnection(_connString);
        using var cmd = new SqlCommand("usp_DeleteUser", conn);
        cmd.CommandType = CommandType.StoredProcedure;
        cmd.Parameters.AddWithValue("@user_id", userId);
        conn.Open();
        cmd.ExecuteNonQuery();
    }

    public DataTable GetActiveUserOrders(decimal minAmount)
    {
        // Matches: dbo.usp_GetActiveUserOrders
        using var conn = new SqlConnection(_connString);
        using var cmd = new SqlCommand("dbo.usp_GetActiveUserOrders", conn);
        cmd.CommandType = CommandType.StoredProcedure;
        cmd.Parameters.AddWithValue("@min_amount", minAmount);
        var adapter = new SqlDataAdapter(cmd);
        var dt = new DataTable();
        adapter.Fill(dt);
        return dt;
    }

    public void NoMatchMethod()
    {
        // No proc reference
        var message = "Hello from UserRepository";
        var query = "SELECT TOP 10 * FROM sys.tables";
    }
}
