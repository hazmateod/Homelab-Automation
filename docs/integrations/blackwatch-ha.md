# BlackWatch Home Assistant health integration

## Architecture findings at 9e4084d

- Browser routes use the HIMP session cookie and administrator dependencies. Machine authentication belongs on a dedicated GET route with no session creation.
- Technitium publishes an atomic report and tracks latest attempt state in the local SQLite attempt journal. PostgreSQL holds inventory membership, host identity and incarnation, endpoint reviews, and automation exclusions. General host health and history rows do not provide the Technitium probe, root capacity and scoped PBS observations.
- Repository constructors on the browser path can initialize tables, and the attempt journal's existing list method opens a writable connection. The integration uses a read-only lookup and a bounded inventory projection. It reuses attempt freshness and the fleet identity projector.
- PBS snapshot classification already occurs in the collector using approved scope. The consumer reads that classification and its age. Discord notifications retain their independent delivery and recovery lifecycle.
- The release baseline is the head of draft PR #12. The dedicated Issue #14 branch stacks on that evidence producer.
