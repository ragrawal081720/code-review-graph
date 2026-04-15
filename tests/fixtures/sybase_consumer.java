// sybase_consumer.java - fixture for consumer scanner tests
// Contains string literals referencing Sybase proc names (matching + non-matching)

import java.sql.CallableStatement;
import java.sql.Connection;

public class OrderService {

    public Object getUser(Connection conn, int userId) throws Exception {
        // Matches: dbo.usp_GetUser
        CallableStatement cs = conn.prepareCall("EXEC dbo.usp_GetUser @user_id = ?");
        cs.setInt(1, userId);
        return cs.executeQuery();
    }

    public Object createOrder(Connection conn, int userId, double amount) throws Exception {
        // Matches: dbo.usp_CreateOrder (schema-qualified form)
        String sql = "EXEC dbo.usp_CreateOrder @user_id = ?, @amount = ?";
        CallableStatement cs = conn.prepareCall(sql);
        cs.setInt(1, userId);
        cs.setDouble(2, amount);
        return cs.executeQuery();
    }

    public void updateStatus(Connection conn, int orderId, String status) throws Exception {
        // Matches: usp_UpdateOrderStatus (bare name without schema)
        String procName = "usp_UpdateOrderStatus";
        CallableStatement cs = conn.prepareCall("EXEC " + procName);
        cs.setInt(1, orderId);
        cs.setString(2, status);
        cs.execute();
    }

    public String getEmail(Connection conn, int userId) throws Exception {
        // Matches: dbo.fn_GetUserEmail
        CallableStatement cs = conn.prepareCall("{? = call dbo.fn_GetUserEmail(?)}");
        cs.setInt(2, userId);
        cs.execute();
        return cs.getString(1);
    }

    public void noMatch(Connection conn) throws Exception {
        // No proc reference - common English words that should NOT match
        String query = "SELECT status FROM some_table WHERE active = 1";
        conn.createStatement().executeQuery(query);
    }
}
