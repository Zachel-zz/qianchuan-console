-- 巨量千川多账户盯盘后台 · PostgreSQL 建表脚本
-- 由 SQLAlchemy 模型自动导出，与 backend/app/models 保持一致。
-- 用法：createdb qianchuan_ops && psql -d qianchuan_ops -f schema.sql
-- 注意：本地开发默认走 SQLite，启动时由 init_db 自动建表 + 灌种子数据。

BEGIN;

CREATE TABLE ad_plans (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	audit_status VARCHAR(16) NOT NULL, 
	bid FLOAT NOT NULL, 
	budget FLOAT NOT NULL, 
	delivery_mode VARCHAR(24) NOT NULL, 
	promotion_scope VARCHAR(8) NOT NULL, 
	roi_goal FLOAT, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_ad_plans_advertiser_id ON ad_plans (advertiser_id);
CREATE INDEX ix_ad_plans_plan_id ON ad_plans (plan_id);

CREATE TABLE advertisers (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	industry VARCHAR(32) NOT NULL, 
	auth_status VARCHAR(16) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	daily_budget FLOAT NOT NULL, 
	business_mode VARCHAR(32) NOT NULL, 
	balance FLOAT, 
	balance_synced_at TIMESTAMP WITHOUT TIME ZONE, 
	balance_error VARCHAR(255) NOT NULL, 
	pace_today_cost FLOAT, 
	pace_baseline_cost FLOAT, 
	pace_sample_days INTEGER NOT NULL, 
	pace_window_hours INTEGER NOT NULL, 
	pace_synced_at TIMESTAMP WITHOUT TIME ZONE, 
	pace_error VARCHAR(255) NOT NULL, 
	roi_target FLOAT, 
	budget_unlimited BOOLEAN NOT NULL, 
	shop_id VARCHAR(64), 
	delivery_status VARCHAR(32) NOT NULL, 
	delivery_opt_status VARCHAR(16) NOT NULL, 
	delivery_plan_id VARCHAR(32) NOT NULL, 
	delivery_plan_name VARCHAR(200) NOT NULL, 
	delivery_plan_budget FLOAT, 
	delivery_plan_roi_goal FLOAT, 
	delivery_anchor_name VARCHAR(128) NOT NULL, 
	delivery_anchor_avatar VARCHAR(512) NOT NULL, 
	delivery_modify_time VARCHAR(32) NOT NULL, 
	delivery_synced_at TIMESTAMP WITHOUT TIME ZONE, 
	delivery_error VARCHAR(255) NOT NULL, 
	last_sync_status VARCHAR(24) NOT NULL, 
	last_sync_at TIMESTAMP WITHOUT TIME ZONE, 
	last_sync_message VARCHAR(255) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE UNIQUE INDEX ix_advertisers_advertiser_id ON advertisers (advertiser_id);

CREATE TABLE api_call_quota (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	window_start TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	call_count INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_quota_window UNIQUE (advertiser_id, window_start)
);
CREATE INDEX ix_api_call_quota_advertiser_id ON api_call_quota (advertiser_id);

CREATE TABLE audit_logs (
	id SERIAL NOT NULL, 
	user_id INTEGER, 
	username VARCHAR(64) NOT NULL, 
	action VARCHAR(64) NOT NULL, 
	resource_type VARCHAR(32) NOT NULL, 
	resource_id VARCHAR(64) NOT NULL, 
	detail_json TEXT NOT NULL, 
	result VARCHAR(16) NOT NULL, 
	ip VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_audit_logs_created_at ON audit_logs (created_at);
CREATE INDEX ix_audit_logs_username ON audit_logs (username);
CREATE INDEX ix_audit_logs_user_id ON audit_logs (user_id);

CREATE TABLE batch_jobs (
	id SERIAL NOT NULL, 
	job_no VARCHAR(40) NOT NULL, 
	request_id VARCHAR(64) NOT NULL, 
	operator_id INTEGER NOT NULL, 
	operator_name VARCHAR(64) NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	action_type VARCHAR(16) NOT NULL, 
	action_value VARCHAR(64) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	total INTEGER NOT NULL, 
	success_count INTEGER NOT NULL, 
	failed_count INTEGER NOT NULL, 
	skipped_count INTEGER NOT NULL, 
	rollback_count INTEGER NOT NULL, 
	abort_requested BOOLEAN NOT NULL, 
	auto_rollback BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	finished_at TIMESTAMP WITHOUT TIME ZONE, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_batch_jobs_request_id ON batch_jobs (request_id);
CREATE UNIQUE INDEX ix_batch_jobs_job_no ON batch_jobs (job_no);
CREATE INDEX ix_batch_jobs_advertiser_id ON batch_jobs (advertiser_id);

CREATE TABLE bridge_material_session (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	plan_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(96) NOT NULL, 
	session_start_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	session_end_at TIMESTAMP WITHOUT TIME ZONE, 
	first_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	align_method VARCHAR(48) NOT NULL, 
	confidence FLOAT NOT NULL, 
	cost FLOAT NOT NULL, 
	gmv FLOAT NOT NULL, 
	order_count FLOAT NOT NULL, 
	snapshot_count INTEGER NOT NULL, 
	evidence TEXT NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_bridge_material_session UNIQUE (advertiser_id, material_id, session_id)
);
CREATE INDEX ix_bridge_session ON bridge_material_session (session_id);
CREATE INDEX ix_bridge_material ON bridge_material_session (advertiser_id, material_id);
CREATE INDEX ix_bridge_material_session_advertiser_id ON bridge_material_session (advertiser_id);

CREATE TABLE bridge_plan_material (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	plan_type VARCHAR(8) NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	material_name VARCHAR(255) NOT NULL, 
	material_source VARCHAR(16) NOT NULL, 
	material_select_type VARCHAR(16) NOT NULL, 
	material_status VARCHAR(24) NOT NULL, 
	audit_status VARCHAR(24) NOT NULL, 
	cover_url VARCHAR(512) NOT NULL, 
	duration INTEGER NOT NULL, 
	aweme_item_id VARCHAR(64) NOT NULL, 
	aweme_ids VARCHAR(255) NOT NULL, 
	product_ids VARCHAR(512) NOT NULL, 
	product_info_json TEXT NOT NULL, 
	stats_cost FLOAT NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_bridge_plan_material UNIQUE (advertiser_id, plan_id, material_id)
);
CREATE INDEX ix_bridge_plan_material_mid ON bridge_plan_material (advertiser_id, material_id);
CREATE INDEX ix_bridge_plan_material_plan ON bridge_plan_material (advertiser_id, plan_id);

CREATE TABLE bridge_plan_product (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	plan_type VARCHAR(8) NOT NULL, 
	product_id VARCHAR(32) NOT NULL, 
	product_name VARCHAR(255) NOT NULL, 
	product_image VARCHAR(512) NOT NULL, 
	audit_status VARCHAR(24) NOT NULL, 
	is_del BOOLEAN NOT NULL, 
	source VARCHAR(24) NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_bridge_plan_product UNIQUE (advertiser_id, plan_id, product_id)
);
CREATE INDEX ix_bridge_plan_product_plan ON bridge_plan_product (advertiser_id, plan_id);
CREATE INDEX ix_bridge_plan_product_product ON bridge_plan_product (advertiser_id, product_id);

CREATE TABLE control_task_material_snapshots (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	task_id VARCHAR(32) NOT NULL, 
	material_ids TEXT NOT NULL, 
	task_status VARCHAR(24) NOT NULL, 
	seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_task_material_snapshot UNIQUE (advertiser_id, plan_id, task_id)
);
CREATE INDEX ix_control_task_material_snapshots_seen_at ON control_task_material_snapshots (seen_at);
CREATE INDEX ix_control_task_material_snapshots_advertiser_id ON control_task_material_snapshots (advertiser_id);

CREATE TABLE creatives (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	creative_id VARCHAR(32) NOT NULL, 
	name VARCHAR(160) NOT NULL, 
	material_type VARCHAR(16) NOT NULL, 
	promotion_scope VARCHAR(8) NOT NULL, 
	tags VARCHAR(128) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_creatives_creative_id ON creatives (creative_id);
CREATE INDEX ix_creatives_advertiser_id ON creatives (advertiser_id);

CREATE TABLE credentials (
	id SERIAL NOT NULL, 
	platform VARCHAR(16) NOT NULL, 
	owner_id VARCHAR(64) NOT NULL, 
	app_key_or_app_id VARCHAR(128) NOT NULL, 
	access_token TEXT NOT NULL, 
	refresh_token TEXT NOT NULL, 
	expires_at TIMESTAMP WITHOUT TIME ZONE, 
	scope_json TEXT NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE dim_products (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	shop_id VARCHAR(64) NOT NULL, 
	shop_name VARCHAR(128) NOT NULL, 
	product_id VARCHAR(32) NOT NULL, 
	name VARCHAR(255) NOT NULL, 
	image_url VARCHAR(512) NOT NULL, 
	category_name VARCHAR(128) NOT NULL, 
	sources VARCHAR(96) NOT NULL, 
	stock_num INTEGER, 
	sell_num INTEGER, 
	first_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_dim_product UNIQUE (advertiser_id, product_id)
);
CREATE INDEX ix_dim_product_adv ON dim_products (advertiser_id);
CREATE INDEX ix_dim_product_category ON dim_products (advertiser_id, category_name);

CREATE TABLE dim_session_hour (
	id SERIAL NOT NULL, 
	session_id VARCHAR(96) NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(64) NOT NULL, 
	stat_date DATE NOT NULL, 
	stat_hour INTEGER NOT NULL, 
	hour_start_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	anchor_name VARCHAR(128) NOT NULL, 
	main_sku VARCHAR(64), 
	live_minutes FLOAT NOT NULL, 
	cost FLOAT NOT NULL, 
	gmv FLOAT NOT NULL, 
	settle_amount FLOAT NOT NULL, 
	settle_order_count FLOAT NOT NULL, 
	pay_order_count FLOAT NOT NULL, 
	refund_amount FLOAT NOT NULL, 
	pv INTEGER, 
	uv INTEGER, 
	avg_watch_count FLOAT, 
	aov FLOAT, 
	cvr FLOAT, 
	gpm FLOAT, 
	traffic_source_split TEXT, 
	snapshot_count INTEGER NOT NULL, 
	coverage_minutes FLOAT NOT NULL, 
	data_source VARCHAR(80) NOT NULL, 
	freshness_at TIMESTAMP WITHOUT TIME ZONE, 
	confidence FLOAT NOT NULL, 
	pending_reason VARCHAR(500) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_session_hour UNIQUE (session_id, stat_date, stat_hour)
);
CREATE INDEX ix_session_hour_session ON dim_session_hour (session_id);
CREATE INDEX ix_dim_session_hour_stat_date ON dim_session_hour (stat_date);
CREATE INDEX ix_session_hour_adv_date ON dim_session_hour (advertiser_id, stat_date);
CREATE INDEX ix_dim_session_hour_advertiser_id ON dim_session_hour (advertiser_id);

CREATE TABLE dim_sku_version (
	id SERIAL NOT NULL, 
	sku_id VARCHAR(64) NOT NULL, 
	version VARCHAR(32) NOT NULL, 
	effective_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	expire_at TIMESTAMP WITHOUT TIME ZONE, 
	price FLOAT, 
	coupon VARCHAR(200) NOT NULL, 
	gift VARCHAR(200) NOT NULL, 
	net_qty VARCHAR(120) NOT NULL, 
	stock INTEGER, 
	change_no VARCHAR(64) NOT NULL, 
	source VARCHAR(40) NOT NULL, 
	evidence VARCHAR(500) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_sku_version UNIQUE (sku_id, version)
);
CREATE INDEX ix_dim_sku_version_sku_id ON dim_sku_version (sku_id);
CREATE INDEX ix_sku_version_effective ON dim_sku_version (sku_id, effective_at);

CREATE TABLE fact_attribution (
	id SERIAL NOT NULL, 
	attribution_id VARCHAR(64) NOT NULL, 
	object_type VARCHAR(24) NOT NULL, 
	object_id VARCHAR(64) NOT NULL, 
	session_id VARCHAR(96) NOT NULL, 
	stat_date DATE, 
	level VARCHAR(16) NOT NULL, 
	contribution_item VARCHAR(48) NOT NULL, 
	contribution_value FLOAT NOT NULL, 
	delta_value FLOAT NOT NULL, 
	evidence_id VARCHAR(96) NOT NULL, 
	comparability VARCHAR(24) NOT NULL, 
	j_level VARCHAR(8) NOT NULL, 
	pending_verification VARCHAR(500) NOT NULL, 
	owner VARCHAR(64) NOT NULL, 
	rule_version VARCHAR(16) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_fact_attribution UNIQUE (attribution_id)
);
CREATE INDEX ix_fact_attr_object ON fact_attribution (object_type, object_id);

CREATE TABLE fact_material_daily (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	stat_date DATE NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	material_name VARCHAR(255) NOT NULL, 
	plan_type VARCHAR(8) NOT NULL, 
	is_direct_deal BOOLEAN NOT NULL, 
	has_product BOOLEAN NOT NULL, 
	cost FLOAT NOT NULL, 
	gmv FLOAT NOT NULL, 
	order_count FLOAT NOT NULL, 
	settle_amount FLOAT NOT NULL, 
	settle_order_count FLOAT NOT NULL, 
	refund_amount FLOAT NOT NULL, 
	refund_order_count FLOAT NOT NULL, 
	roi FLOAT NOT NULL, 
	pay_roi FLOAT NOT NULL, 
	source_topic VARCHAR(48) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_fact_material_daily UNIQUE (advertiser_id, stat_date, material_id, plan_type)
);
CREATE INDEX ix_fact_material_daily_mid ON fact_material_daily (advertiser_id, material_id);
CREATE INDEX ix_fact_material_daily_date ON fact_material_daily (advertiser_id, stat_date);

CREATE TABLE live_auto_boost_events (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	scenario VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	stat_date DATE, 
	session_start_at VARCHAR(32) NOT NULL, 
	action VARCHAR(16) NOT NULL, 
	decision VARCHAR(24) NOT NULL, 
	reason_code VARCHAR(40) NOT NULL, 
	reason VARCHAR(500) NOT NULL, 
	rule_tier VARCHAR(8) NOT NULL, 
	rule_condition VARCHAR(32) NOT NULL, 
	session_roi FLOAT, 
	target_roi FLOAT, 
	roi_ratio FLOAT, 
	threshold_roi FLOAT, 
	roi_source VARCHAR(32) NOT NULL, 
	material_ids TEXT NOT NULL, 
	material_count INTEGER NOT NULL, 
	task_id VARCHAR(32) NOT NULL, 
	budget FLOAT, 
	duration_hours FLOAT, 
	cost FLOAT, 
	order_count INTEGER, 
	real_execute BOOLEAN NOT NULL, 
	ok BOOLEAN NOT NULL, 
	code INTEGER, 
	message VARCHAR(500) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_live_auto_boost_events_scenario ON live_auto_boost_events (scenario);
CREATE INDEX ix_live_auto_boost_events_advertiser_id ON live_auto_boost_events (advertiser_id);
CREATE INDEX ix_auto_boost_task ON live_auto_boost_events (task_id);
CREATE INDEX ix_auto_boost_adv_date ON live_auto_boost_events (advertiser_id, stat_date);

CREATE TABLE live_auto_boost_setting_audits (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	scenario VARCHAR(32) NOT NULL, 
	operator VARCHAR(64) NOT NULL, 
	before TEXT NOT NULL, 
	after TEXT NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_live_auto_boost_setting_audits_scenario ON live_auto_boost_setting_audits (scenario);
CREATE INDEX ix_live_auto_boost_setting_audits_advertiser_id ON live_auto_boost_setting_audits (advertiser_id);

CREATE TABLE live_auto_boost_settings (
	id INTEGER NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	default_roi_ratio FLOAT NOT NULL, 
	room_ratios TEXT NOT NULL, 
	boost_mode VARCHAR(16) NOT NULL, 
	default_budget FLOAT NOT NULL, 
	default_duration_hours FLOAT NOT NULL, 
	stop_cost_ratio FLOAT NOT NULL, 
	max_materials_per_round INTEGER NOT NULL, 
	min_session_hours FLOAT NOT NULL, 
	cost_target FLOAT, 
	stock_enabled BOOLEAN NOT NULL, 
	stock_roi_ratio FLOAT NOT NULL, 
	stock_cost_ratio FLOAT NOT NULL, 
	stock_pack_size INTEGER NOT NULL, 
	stock_budget FLOAT NOT NULL, 
	stock_duration_hours FLOAT NOT NULL, 
	updated_by VARCHAR(64) NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);

CREATE TABLE live_auto_stop_runs (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	scenario VARCHAR(32) NOT NULL, 
	rule VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	session_start_at VARCHAR(32) NOT NULL, 
	hour_index INTEGER NOT NULL, 
	session_hours FLOAT, 
	session_cost FLOAT, 
	session_settle FLOAT, 
	session_roi FLOAT, 
	target_roi FLOAT, 
	roi_ratio FLOAT, 
	threshold_roi FLOAT, 
	status VARCHAR(16) NOT NULL, 
	reason_code VARCHAR(48) NOT NULL, 
	reason VARCHAR(500) NOT NULL, 
	task_total INTEGER NOT NULL, 
	stopped_tasks TEXT NOT NULL, 
	paused_tasks TEXT NOT NULL, 
	task_results TEXT NOT NULL, 
	real_execute BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_auto_stop_node UNIQUE (advertiser_id, plan_id, session_start_at, rule, hour_index)
);
CREATE INDEX ix_auto_stop_adv ON live_auto_stop_runs (advertiser_id);

CREATE TABLE live_automation_rules (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	scenario VARCHAR(32) NOT NULL, 
	rules TEXT NOT NULL, 
	updated_by VARCHAR(64) NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_automation_rule_scope UNIQUE (advertiser_id, scenario)
);
CREATE INDEX ix_live_automation_rules_scenario ON live_automation_rules (scenario);
CREATE INDEX ix_live_automation_rules_advertiser_id ON live_automation_rules (advertiser_id);

CREATE TABLE live_aweme_materials (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	aweme_item_id VARCHAR(64) NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	in_plan BOOLEAN NOT NULL, 
	is_day_baseline BOOLEAN NOT NULL, 
	baseline_date DATE, 
	first_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_aweme_material UNIQUE (advertiser_id, aweme_item_id)
);
CREATE INDEX ix_aweme_material_adv_day ON live_aweme_materials (advertiser_id, is_day_baseline);
CREATE INDEX ix_live_aweme_materials_advertiser_id ON live_aweme_materials (advertiser_id);

CREATE TABLE live_big_event_windows (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	start_date DATE NOT NULL, 
	end_date DATE NOT NULL, 
	remark VARCHAR(200) NOT NULL, 
	enabled BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_big_event_window_date ON live_big_event_windows (start_date, end_date);
CREATE INDEX ix_live_big_event_windows_advertiser_id ON live_big_event_windows (advertiser_id);

CREATE TABLE live_cost_snapshots (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	scope VARCHAR(16) NOT NULL, 
	dimension_id VARCHAR(64) NOT NULL, 
	material_name VARCHAR(255) NOT NULL, 
	source_key VARCHAR(24) NOT NULL, 
	stat_date DATE NOT NULL, 
	captured_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	cost NUMERIC(14, 2) NOT NULL, 
	settle_amount NUMERIC(14, 2) NOT NULL, 
	settle_order_count FLOAT NOT NULL, 
	pay_order_count FLOAT NOT NULL, 
	gmv NUMERIC(14, 2) NOT NULL, 
	refund_amount NUMERIC(14, 2) NOT NULL, 
	refund_order_count FLOAT NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_live_snapshot_adv_date ON live_cost_snapshots (advertiser_id, stat_date);
CREATE INDEX ix_live_snapshot_adv_scope_time ON live_cost_snapshots (advertiser_id, scope, captured_at);
CREATE INDEX ix_live_cost_snapshots_advertiser_id ON live_cost_snapshots (advertiser_id);

CREATE TABLE live_material_add_records (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	aweme_item_id VARCHAR(64) NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	video_id VARCHAR(64) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	image_mode VARCHAR(32) NOT NULL, 
	first_attempt_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_attempt_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	added_at TIMESTAMP WITHOUT TIME ZONE, 
	stat_date DATE, 
	attempts INTEGER NOT NULL, 
	code INTEGER, 
	ok BOOLEAN NOT NULL, 
	message VARCHAR(500) NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_material_add_record UNIQUE (advertiser_id, plan_id, aweme_item_id)
);
CREATE INDEX ix_live_material_add_records_advertiser_id ON live_material_add_records (advertiser_id);
CREATE INDEX ix_material_add_adv_date ON live_material_add_records (advertiser_id, stat_date);

CREATE TABLE live_material_pool_items (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	in_plan BOOLEAN NOT NULL, 
	material_status VARCHAR(24) NOT NULL, 
	audit_status VARCHAR(24) NOT NULL, 
	title VARCHAR(255) NOT NULL, 
	cover_url VARCHAR(500) NOT NULL, 
	duration INTEGER NOT NULL, 
	cost_today FLOAT NOT NULL, 
	first_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	last_seen_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	plan_joined_at TIMESTAMP WITHOUT TIME ZONE, 
	material_created_at TIMESTAMP WITHOUT TIME ZONE, 
	is_baseline BOOLEAN NOT NULL, 
	seen BOOLEAN NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_material_pool_item UNIQUE (advertiser_id, material_id)
);
CREATE INDEX ix_live_material_pool_items_advertiser_id ON live_material_pool_items (advertiser_id);
CREATE INDEX ix_material_pool_adv_seen ON live_material_pool_items (advertiser_id, seen);

CREATE TABLE live_plan_status_events (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	plan_name VARCHAR(200) NOT NULL, 
	status VARCHAR(32) NOT NULL, 
	opt_status VARCHAR(16) NOT NULL, 
	prev_status VARCHAR(32) NOT NULL, 
	observed_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	plan_modify_time VARCHAR(32) NOT NULL, 
	probe_interval_seconds INTEGER NOT NULL, 
	is_baseline BOOLEAN NOT NULL, 
	retry_count INTEGER NOT NULL, 
	observation_gap_seconds INTEGER NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_live_plan_status_events_advertiser_id ON live_plan_status_events (advertiser_id);
CREATE INDEX ix_live_status_adv_time ON live_plan_status_events (advertiser_id, observed_at);

CREATE TABLE live_rooms (
	id SERIAL NOT NULL, 
	room_id VARCHAR(64) NOT NULL, 
	name VARCHAR(128) NOT NULL, 
	advertiser_id VARCHAR(32), 
	status VARCHAR(16) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (room_id)
);
CREATE INDEX ix_live_rooms_advertiser_id ON live_rooms (advertiser_id);

CREATE TABLE live_speed_controls (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	plan_name VARCHAR(200) NOT NULL, 
	kind VARCHAR(16) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	budget FLOAT NOT NULL, 
	duration_hours FLOAT NOT NULL, 
	external_action VARCHAR(64) NOT NULL, 
	task_id VARCHAR(32) NOT NULL, 
	platform_code INTEGER, 
	platform_message VARCHAR(500) NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	expires_at TIMESTAMP WITHOUT TIME ZONE, 
	stopped_at TIMESTAMP WITHOUT TIME ZONE, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX ix_live_speed_adv_status ON live_speed_controls (advertiser_id, status);
CREATE INDEX ix_live_speed_controls_advertiser_id ON live_speed_controls (advertiser_id);
CREATE INDEX ix_live_speed_adv_plan ON live_speed_controls (advertiser_id, plan_id);

CREATE TABLE live_stock_boost_runs (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	scenario VARCHAR(32) NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	session_start_at VARCHAR(32) NOT NULL, 
	stat_date DATE, 
	status VARCHAR(16) NOT NULL, 
	reason_code VARCHAR(40) NOT NULL, 
	reason VARCHAR(500) NOT NULL, 
	lookback_days INTEGER NOT NULL, 
	plan_cost FLOAT, 
	plan_roi FLOAT, 
	roi_floor FLOAT, 
	cost_floor FLOAT, 
	material_count INTEGER NOT NULL, 
	package_count INTEGER NOT NULL, 
	packages TEXT NOT NULL, 
	real_execute BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_stock_boost_session UNIQUE (advertiser_id, plan_id, session_start_at)
);
CREATE INDEX ix_live_stock_boost_runs_scenario ON live_stock_boost_runs (scenario);
CREATE INDEX ix_stock_boost_adv ON live_stock_boost_runs (advertiser_id, plan_id);

CREATE TABLE material_tag_links (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	material_id VARCHAR(64) NOT NULL, 
	tag_id INTEGER NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_material_tag_link UNIQUE (advertiser_id, material_id, tag_id)
);
CREATE INDEX ix_material_tag_links_advertiser_id ON material_tag_links (advertiser_id);
CREATE INDEX ix_material_tag_link_material ON material_tag_links (advertiser_id, material_id);
CREATE INDEX ix_material_tag_links_tag_id ON material_tag_links (tag_id);

CREATE TABLE material_tags (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	name VARCHAR(32) NOT NULL, 
	created_by VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_material_tag_name UNIQUE (advertiser_id, name)
);
CREATE INDEX ix_material_tags_advertiser_id ON material_tags (advertiser_id);

CREATE TABLE metric_points (
	id SERIAL NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	dimension_type VARCHAR(16) NOT NULL, 
	dimension_id VARCHAR(32) NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	metric_scope VARCHAR(16) NOT NULL, 
	promotion_scope VARCHAR(8) NOT NULL, 
	granularity VARCHAR(8) NOT NULL, 
	stat_date DATE NOT NULL, 
	stat_hour INTEGER NOT NULL, 
	cost NUMERIC(14, 2) NOT NULL, 
	revenue NUMERIC(14, 2), 
	order_count INTEGER NOT NULL, 
	click_count INTEGER NOT NULL, 
	show_count INTEGER NOT NULL, 
	convert_count INTEGER NOT NULL, 
	roi NUMERIC(10, 4), 
	settle_amount NUMERIC(14, 2), 
	settle_order_count INTEGER NOT NULL, 
	refund_amount NUMERIC(14, 2), 
	refund_order_count INTEGER NOT NULL, 
	refund_rate NUMERIC(8, 4), 
	real_settle_amount NUMERIC(14, 2), 
	pay_roi NUMERIC(10, 4), 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_metric_point UNIQUE (advertiser_id, dimension_type, dimension_id, source, metric_scope, promotion_scope, granularity, stat_date, stat_hour)
);
CREATE INDEX ix_metric_points_stat_date ON metric_points (stat_date);
CREATE INDEX ix_metric_points_advertiser_id ON metric_points (advertiser_id);

CREATE TABLE metric_registry (
	id SERIAL NOT NULL, 
	metric_key VARCHAR(64) NOT NULL, 
	metric_name VARCHAR(64) NOT NULL, 
	business_def VARCHAR(500) NOT NULL, 
	numerator VARCHAR(200) NOT NULL, 
	denominator VARCHAR(200) NOT NULL, 
	stat_window VARCHAR(80) NOT NULL, 
	update_time VARCHAR(40) NOT NULL, 
	data_source VARCHAR(120) NOT NULL, 
	granularity VARCHAR(40) NOT NULL, 
	comparability VARCHAR(200) NOT NULL, 
	version VARCHAR(16) NOT NULL, 
	owner VARCHAR(64) NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	note VARCHAR(500) NOT NULL, 
	effective_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_by VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_metric_registry_version UNIQUE (metric_key, version)
);
CREATE INDEX ix_metric_registry_key ON metric_registry (metric_key);

CREATE TABLE permissions (
	id SERIAL NOT NULL, 
	code VARCHAR(64) NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	module VARCHAR(32) NOT NULL, 
	phase INTEGER NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (code)
);

CREATE TABLE roles (
	id SERIAL NOT NULL, 
	code VARCHAR(32) NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	description VARCHAR(255) NOT NULL, 
	is_system BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	UNIQUE (code)
);

CREATE TABLE shop_advertiser_map (
	shop_id VARCHAR(64) NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	is_primary BOOLEAN NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (shop_id, advertiser_id)
);

CREATE TABLE sync_runs (
	id SERIAL NOT NULL, 
	source VARCHAR(16) NOT NULL, 
	granularity VARCHAR(8) NOT NULL, 
	stat_date DATE NOT NULL, 
	advertiser_id VARCHAR(32) NOT NULL, 
	status VARCHAR(24) NOT NULL, 
	row_count INTEGER NOT NULL, 
	message VARCHAR(255) NOT NULL, 
	started_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	finished_at TIMESTAMP WITHOUT TIME ZONE, 
	PRIMARY KEY (id)
);

CREATE TABLE batch_job_items (
	id SERIAL NOT NULL, 
	job_id INTEGER NOT NULL, 
	plan_pk INTEGER NOT NULL, 
	plan_id VARCHAR(32) NOT NULL, 
	plan_name VARCHAR(160) NOT NULL, 
	field VARCHAR(16) NOT NULL, 
	old_value VARCHAR(64) NOT NULL, 
	new_value VARCHAR(64) NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	message VARCHAR(255) NOT NULL, 
	api_path VARCHAR(160) NOT NULL, 
	params_json TEXT NOT NULL, 
	result_id VARCHAR(32) NOT NULL, 
	duration_ms INTEGER, 
	executed_at TIMESTAMP WITHOUT TIME ZONE, 
	PRIMARY KEY (id), 
	FOREIGN KEY(job_id) REFERENCES batch_jobs (id) ON DELETE CASCADE
);
CREATE INDEX ix_batch_job_items_job_id ON batch_job_items (job_id);

CREATE TABLE role_permissions (
	role_id INTEGER NOT NULL, 
	permission_id INTEGER NOT NULL, 
	PRIMARY KEY (role_id, permission_id), 
	FOREIGN KEY(role_id) REFERENCES roles (id) ON DELETE CASCADE, 
	FOREIGN KEY(permission_id) REFERENCES permissions (id) ON DELETE CASCADE
);

CREATE TABLE users (
	id SERIAL NOT NULL, 
	username VARCHAR(64) NOT NULL, 
	name VARCHAR(64) NOT NULL, 
	password_hash VARCHAR(255) NOT NULL, 
	role_id INTEGER NOT NULL, 
	status VARCHAR(16) NOT NULL, 
	data_scope VARCHAR(16) NOT NULL, 
	must_change_password BOOLEAN NOT NULL, 
	last_login_at TIMESTAMP WITHOUT TIME ZONE, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	FOREIGN KEY(role_id) REFERENCES roles (id)
);
CREATE UNIQUE INDEX ix_users_username ON users (username);

CREATE TABLE user_account_scope (
	id SERIAL NOT NULL, 
	user_id INTEGER NOT NULL, 
	resource_type VARCHAR(16) NOT NULL, 
	resource_id VARCHAR(64) NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_user_resource UNIQUE (user_id, resource_type, resource_id), 
	FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);
CREATE INDEX ix_user_account_scope_user_id ON user_account_scope (user_id);


COMMIT;

