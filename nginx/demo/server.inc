# Included in the server block by default.conf, in demo mode only.
limit_req_status 429;

if ($demo_blocked) { return 404; }
if ($demo_too_big) { return 413; }

error_page 429 @demo_limited;
location @demo_limited {
    default_type application/json;
    return 429 '{"detail":"Too many requests. Wait a minute and try again."}';
}
