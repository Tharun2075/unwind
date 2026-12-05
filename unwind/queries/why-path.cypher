// Why is this write in REVIEW? One path: bad agent -> its bad write -> ... -> this write -> the field -> the later untainted write -> the agent that made it.
MATCH (i:Incident {id: $iid})
MATCH p = (src:Agent)-[:WROTE]->(bad:Write)<-[:DERIVED_FROM*0..8]-(w:Write {id: $write})-[:ON]->(:Field)<-[:ON]-(later:Write)<-[:WROTE]-(by:Agent)
WHERE src.name = i.agent AND bad.seq >= i.since_seq AND later.seq > w.seq AND by.name <> 'unwind'
  AND NOT EXISTS { MATCH (i)-[:TAINTED]->(later) }
RETURN [n IN nodes(p) | coalesce(n.name, n.key, n.id + ' ' + n.field + '=' + n.new)] AS why
ORDER BY length(p) LIMIT 1
