// sybase_consumer.cpp - fixture for consumer scanner tests

#include <string>
#include <sybdb.h>

class SybaseClient {
public:
    void getUserOrders(int userId) {
        // Matches: dbo.usp_GetUserOrders
        std::string proc = "EXEC dbo.usp_GetUserOrders @user_id = ?";
        execute(proc, userId);
    }

    void updateOrderStatus(int orderId, const std::string& status) {
        // Matches: usp_UpdateOrderStatus
        std::string proc = "usp_UpdateOrderStatus";
        executeProc(proc, orderId, status);
    }

    void noMatchMethod() {
        // No proc reference - common words should not match
        std::string message = "Processing complete";
        std::string description = "active order";
    }

private:
    void execute(const std::string& sql, ...) {}
    void executeProc(const std::string& name, ...) {}
};
