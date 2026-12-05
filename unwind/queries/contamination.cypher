// Agent contamination map: per agent, the shortest and longest taint chain from the bad agent's writes, and how many of its writes are tainted.
MATCH (i:Incident {id: $iid})
MATCH (b:Agent)-[:WROTE]->(w:Write)
WHERE w.seq >= i.since_seq
WITH i, b.name AS agent, count(w) AS all_writes
MATCH q = (src:Agent)-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*1..8]-(t:Write)<-[:WROTE]-(:Agent {name: agent})
WHERE src.name = i.agent AND bad.seq >= i.since_seq AND agent <> i.agent
WITH agent, all_writes, t, min(length(q)) - 2 AS hop
RETURN agent, min(hop) AS first_hop, max(hop) AS deepest_hop, count(t) AS tainted_writes, all_writes
ORDER BY first_hop, tainted_writes DESC
