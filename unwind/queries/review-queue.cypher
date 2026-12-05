// Review queue ranked by damage: for each REVIEW verdict, how many later writes were derived from it.
MATCH (:Incident {id: $iid})-[v:VERDICT {kind: 'REVIEW'}]->(w:Write)
OPTIONAL MATCH (d:Write)-[:DERIVED_FROM*1..8]->(w)
RETURN w.id AS write, w.field AS field, v.reason AS reason, count(DISTINCT d) AS downstream
ORDER BY downstream DESC, write
