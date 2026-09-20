-- Script Lua para liberação segura e atômica de lock distribuído (Redlock pattern)
-- KEYS[1]: Identificador da chave de lock (ex: lock:idempotency:<uuid>)
-- ARGV[1]: Token único da requisição (ex: request_id ou UUID efêmero)
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
