#!/usr/bin/env bash
# sybase_consumer.sh - fixture for consumer scanner tests

SYBASE_SERVER="${SYBASE_SERVER:-myserver}"
SYBASE_DB="${SYBASE_DB:-mydb}"

get_user() {
    local user_id="$1"
    # Matches: dbo.usp_GetUser
    isql -S "$SYBASE_SERVER" -D "$SYBASE_DB" -U sa -P "" << EOF
EXEC dbo.usp_GetUser @user_id = $user_id
GO
EOF
}

create_order() {
    local user_id="$1"
    local amount="$2"
    # Matches: dbo.usp_CreateOrder
    isql -S "$SYBASE_SERVER" -D "$SYBASE_DB" -U sa -P "" << EOF
EXEC dbo.usp_CreateOrder @user_id = $user_id, @amount = $amount
GO
EOF
}

no_match_function() {
    # No proc reference
    echo "Running backup job"
    local status="active"
    echo "Status: $status"
}
