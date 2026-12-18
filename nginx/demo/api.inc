# Included in `location /api/` by default.conf, in demo mode only. Zones: zones.conf.
limit_req zone=demo_login   burst=5 nodelay;
limit_req zone=demo_capture burst=5 nodelay;
limit_req zone=demo_import  burst=5 nodelay;
limit_req zone=demo_ask     burst=5 nodelay;
