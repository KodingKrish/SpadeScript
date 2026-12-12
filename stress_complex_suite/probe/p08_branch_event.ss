// EXPECT: bg
event log_analytics {
    write["bg"];
};
branch_event[log_analytics];
wait[200ms];
