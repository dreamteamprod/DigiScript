-- A database written by the DigiScript v0.10.1 server (schema be353176c064), used by
-- dist/smoke_test.py to check that an old install upgrades. It holds one admin user
-- ("smoke", with the password in that script), one show and a two line script.
-- Created through that release's own API, so do not edit it to match newer schemas.
BEGIN TRANSACTION;
CREATE TABLE act (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	name VARCHAR, 
	interval_after BOOLEAN, 
	first_scene_id INTEGER, 
	previous_act_id INTEGER, 
	CONSTRAINT pk_act PRIMARY KEY (id), 
	CONSTRAINT fk_act_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id), 
	CONSTRAINT fk_act_first_scene_id_scene FOREIGN KEY(first_scene_id) REFERENCES scene (id), 
	CONSTRAINT fk_act_previous_act_id_act FOREIGN KEY(previous_act_id) REFERENCES act (id)
);
INSERT INTO "act" VALUES(1,1,'Act 1',0,1,NULL);
CREATE TABLE alembic_version (
	version_num VARCHAR(32) NOT NULL, 
	CONSTRAINT pk_alembic_version PRIMARY KEY (version_num)
);
INSERT INTO "alembic_version" VALUES('be353176c064');
CREATE TABLE "cast" (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	first_name VARCHAR, 
	last_name VARCHAR, 
	CONSTRAINT pk_cast PRIMARY KEY (id), 
	CONSTRAINT fk_cast_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id)
);
CREATE TABLE character (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	played_by INTEGER, 
	name VARCHAR, 
	description VARCHAR, 
	CONSTRAINT pk_character PRIMARY KEY (id), 
	CONSTRAINT fk_character_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id), 
	CONSTRAINT fk_character_played_by_cast FOREIGN KEY(played_by) REFERENCES "cast" (id)
);
INSERT INTO "character" VALUES(1,1,NULL,'Hamlet',NULL);
CREATE TABLE character_group (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	name VARCHAR, 
	description VARCHAR, 
	CONSTRAINT pk_character_group PRIMARY KEY (id), 
	CONSTRAINT fk_character_group_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id)
);
CREATE TABLE character_group_association (
	character_group_id INTEGER NOT NULL, 
	character_id INTEGER NOT NULL, 
	CONSTRAINT pk_character_group_association PRIMARY KEY (character_group_id, character_id), 
	CONSTRAINT fk_character_group_association_character_group_id_character_group FOREIGN KEY(character_group_id) REFERENCES character_group (id), 
	CONSTRAINT fk_character_group_association_character_id_character FOREIGN KEY(character_id) REFERENCES character (id)
);
CREATE TABLE cue (
	id INTEGER NOT NULL, 
	cue_type_id INTEGER, 
	ident VARCHAR, 
	CONSTRAINT pk_cue PRIMARY KEY (id), 
	CONSTRAINT fk_cue_cue_type_id_cuetypes FOREIGN KEY(cue_type_id) REFERENCES cuetypes (id)
);
CREATE TABLE cuetypes (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	prefix VARCHAR(5), 
	description VARCHAR(100), 
	colour VARCHAR, 
	CONSTRAINT pk_cuetypes PRIMARY KEY (id), 
	CONSTRAINT fk_cuetypes_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id)
);
CREATE TABLE microphone_allocations (
	mic_id INTEGER NOT NULL, 
	scene_id INTEGER NOT NULL, 
	character_id INTEGER NOT NULL, 
	CONSTRAINT pk_microphone_allocations PRIMARY KEY (mic_id, scene_id, character_id), 
	CONSTRAINT fk_microphone_allocations_mic_id_microphones FOREIGN KEY(mic_id) REFERENCES microphones (id), 
	CONSTRAINT fk_microphone_allocations_scene_id_scene FOREIGN KEY(scene_id) REFERENCES scene (id), 
	CONSTRAINT fk_microphone_allocations_character_id_character FOREIGN KEY(character_id) REFERENCES character (id)
);
CREATE TABLE microphones (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	name VARCHAR, 
	description VARCHAR, 
	CONSTRAINT pk_microphones PRIMARY KEY (id), 
	CONSTRAINT fk_microphones_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id)
);
CREATE TABLE rbac_user_cuetypes (
	user_id INTEGER NOT NULL, 
	cuetypes_id INTEGER NOT NULL, 
	rbac_permissions INTEGER, 
	CONSTRAINT pk_rbac_user_cuetypes PRIMARY KEY (user_id, cuetypes_id), 
	CONSTRAINT fk_rbac_user_cuetypes_user_id_user FOREIGN KEY(user_id) REFERENCES user (id), 
	CONSTRAINT fk_rbac_user_cuetypes_cuetypes_id_cuetypes FOREIGN KEY(cuetypes_id) REFERENCES cuetypes (id)
);
CREATE TABLE rbac_user_script (
	user_id INTEGER NOT NULL, 
	script_id INTEGER NOT NULL, 
	rbac_permissions INTEGER, 
	CONSTRAINT pk_rbac_user_script PRIMARY KEY (user_id, script_id), 
	CONSTRAINT fk_rbac_user_script_user_id_user FOREIGN KEY(user_id) REFERENCES user (id), 
	CONSTRAINT fk_rbac_user_script_script_id_script FOREIGN KEY(script_id) REFERENCES script (id)
);
CREATE TABLE rbac_user_shows (
	user_id INTEGER NOT NULL, 
	shows_id INTEGER NOT NULL, 
	rbac_permissions INTEGER, 
	CONSTRAINT pk_rbac_user_shows PRIMARY KEY (user_id, shows_id), 
	CONSTRAINT fk_rbac_user_shows_user_id_user FOREIGN KEY(user_id) REFERENCES user (id), 
	CONSTRAINT fk_rbac_user_shows_shows_id_shows FOREIGN KEY(shows_id) REFERENCES shows (id)
);
CREATE TABLE scene (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	act_id INTEGER, 
	name VARCHAR, 
	previous_scene_id INTEGER, 
	CONSTRAINT pk_scene PRIMARY KEY (id), 
	CONSTRAINT fk_scene_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id), 
	CONSTRAINT fk_scene_act_id_act FOREIGN KEY(act_id) REFERENCES act (id), 
	CONSTRAINT fk_scene_previous_scene_id_scene FOREIGN KEY(previous_scene_id) REFERENCES scene (id)
);
INSERT INTO "scene" VALUES(1,1,1,'Scene 1',NULL);
CREATE TABLE script (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	current_revision INTEGER, 
	CONSTRAINT pk_script PRIMARY KEY (id), 
	CONSTRAINT fk_script_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id), 
	CONSTRAINT fk_script_current_revision_script_revisions FOREIGN KEY(current_revision) REFERENCES script_revisions (id)
);
INSERT INTO "script" VALUES(1,1,1);
CREATE TABLE script_cue_association (
	revision_id INTEGER NOT NULL, 
	line_id INTEGER NOT NULL, 
	cue_id INTEGER NOT NULL, 
	CONSTRAINT pk_script_cue_association PRIMARY KEY (revision_id, line_id, cue_id), 
	CONSTRAINT fk_script_cue_association_revision_id_script_revisions FOREIGN KEY(revision_id) REFERENCES script_revisions (id), 
	CONSTRAINT fk_script_cue_association_line_id_script_lines FOREIGN KEY(line_id) REFERENCES script_lines (id), 
	CONSTRAINT fk_script_cue_association_cue_id_cue FOREIGN KEY(cue_id) REFERENCES cue (id)
);
CREATE TABLE script_line_cuts (
	line_part_id INTEGER NOT NULL, 
	revision_id INTEGER NOT NULL, 
	CONSTRAINT pk_script_line_cuts PRIMARY KEY (line_part_id, revision_id), 
	CONSTRAINT fk_script_line_cuts_line_part_id_script_line_parts FOREIGN KEY(line_part_id) REFERENCES script_line_parts (id), 
	CONSTRAINT fk_script_line_cuts_revision_id_script_revisions FOREIGN KEY(revision_id) REFERENCES script_revisions (id)
);
CREATE TABLE script_line_parts (
	id INTEGER NOT NULL, 
	line_id INTEGER, 
	part_index INTEGER, 
	character_id INTEGER, 
	character_group_id INTEGER, 
	line_text VARCHAR, 
	CONSTRAINT pk_script_line_parts PRIMARY KEY (id), 
	CONSTRAINT fk_script_line_parts_line_id_script_lines FOREIGN KEY(line_id) REFERENCES script_lines (id), 
	CONSTRAINT fk_script_line_parts_character_id_character FOREIGN KEY(character_id) REFERENCES character (id), 
	CONSTRAINT fk_script_line_parts_character_group_id_character_group FOREIGN KEY(character_group_id) REFERENCES character_group (id)
);
INSERT INTO "script_line_parts" VALUES(1,1,0,1,NULL,'To be or not to be');
INSERT INTO "script_line_parts" VALUES(2,2,0,1,NULL,'That is the question');
CREATE TABLE script_line_revision_association (
	revision_id INTEGER NOT NULL, 
	line_id INTEGER NOT NULL, 
	next_line_id INTEGER, 
	previous_line_id INTEGER, 
	CONSTRAINT pk_script_line_revision_association PRIMARY KEY (revision_id, line_id), 
	CONSTRAINT fk_script_line_revision_association_revision_id_script_revisions FOREIGN KEY(revision_id) REFERENCES script_revisions (id), 
	CONSTRAINT fk_script_line_revision_association_line_id_script_lines FOREIGN KEY(line_id) REFERENCES script_lines (id), 
	CONSTRAINT fk_script_line_revision_association_next_line_id_script_lines FOREIGN KEY(next_line_id) REFERENCES script_lines (id), 
	CONSTRAINT fk_script_line_revision_association_previous_line_id_script_lines FOREIGN KEY(previous_line_id) REFERENCES script_lines (id)
);
INSERT INTO "script_line_revision_association" VALUES(1,1,2,NULL);
INSERT INTO "script_line_revision_association" VALUES(1,2,NULL,1);
CREATE TABLE script_lines (
	id INTEGER NOT NULL, 
	act_id INTEGER, 
	scene_id INTEGER, 
	page INTEGER, 
	stage_direction BOOLEAN, 
	stage_direction_style_id INTEGER, 
	CONSTRAINT pk_script_lines PRIMARY KEY (id), 
	CONSTRAINT fk_script_lines_act_id_act FOREIGN KEY(act_id) REFERENCES act (id), 
	CONSTRAINT fk_script_lines_scene_id_scene FOREIGN KEY(scene_id) REFERENCES scene (id), 
	CONSTRAINT fk_script_lines_stage_direction_style_id_stage_direction_styles FOREIGN KEY(stage_direction_style_id) REFERENCES stage_direction_styles (id) ON DELETE SET NULL
);
INSERT INTO "script_lines" VALUES(1,1,1,1,0,NULL);
INSERT INTO "script_lines" VALUES(2,1,1,1,0,NULL);
CREATE TABLE script_revisions (
	id INTEGER NOT NULL, 
	script_id INTEGER, 
	revision INTEGER, 
	created_at DATETIME, 
	edited_at DATETIME, 
	description VARCHAR, 
	previous_revision_id INTEGER, 
	CONSTRAINT pk_script_revisions PRIMARY KEY (id), 
	CONSTRAINT fk_script_revisions_script_id_script FOREIGN KEY(script_id) REFERENCES script (id), 
	CONSTRAINT fk_script_revisions_previous_revision_id_script_revisions FOREIGN KEY(previous_revision_id) REFERENCES script_revisions (id) ON DELETE SET NULL
);
INSERT INTO "script_revisions" VALUES(1,1,1,'2026-12-17 01:18:06.903015','2026-12-17 01:18:06.996530','Initial script revision',NULL);
CREATE TABLE sessions (
	internal_id VARCHAR(255) NOT NULL, 
	remote_ip VARCHAR(255), 
	last_ping FLOAT, 
	last_pong FLOAT, 
	is_editor BOOLEAN, 
	user_id INTEGER, 
	CONSTRAINT pk_sessions PRIMARY KEY (internal_id), 
	CONSTRAINT fk_sessions_user_id_user FOREIGN KEY(user_id) REFERENCES user (id)
);
CREATE TABLE shows (
	id INTEGER NOT NULL, 
	name VARCHAR(100), 
	start_date DATE, 
	end_date DATE, 
	created_at DATETIME, 
	edited_at DATETIME, 
	first_act_id INTEGER, 
	current_session_id INTEGER, 
	CONSTRAINT pk_shows PRIMARY KEY (id), 
	CONSTRAINT fk_shows_first_act_id_act FOREIGN KEY(first_act_id) REFERENCES act (id), 
	CONSTRAINT fk_shows_current_session_id_showsession FOREIGN KEY(current_session_id) REFERENCES showsession (id)
);
INSERT INTO "shows" VALUES(1,'Smoke Test Show','2030-01-01','2030-01-02','2026-12-17 01:18:06.903015','2026-12-17 01:18:06.903015',1,NULL);
CREATE TABLE showsession (
	id INTEGER NOT NULL, 
	show_id INTEGER, 
	start_date_time DATETIME, 
	end_date_time DATETIME, 
	user_id INTEGER, 
	client_internal_id VARCHAR(255), 
	last_client_internal_id VARCHAR(255), 
	latest_line_ref VARCHAR, 
	CONSTRAINT pk_showsession PRIMARY KEY (id), 
	CONSTRAINT fk_showsession_show_id_shows FOREIGN KEY(show_id) REFERENCES shows (id), 
	CONSTRAINT fk_showsession_user_id_user FOREIGN KEY(user_id) REFERENCES user (id), 
	CONSTRAINT fk_showsession_client_internal_id_sessions FOREIGN KEY(client_internal_id) REFERENCES sessions (internal_id)
);
CREATE TABLE stage_direction_styles (
	id INTEGER NOT NULL, 
	script_id INTEGER, 
	description VARCHAR, 
	bold BOOLEAN, 
	italic BOOLEAN, 
	underline BOOLEAN, 
	text_format VARCHAR, 
	text_colour VARCHAR, 
	enable_background_colour BOOLEAN, 
	background_colour VARCHAR, 
	CONSTRAINT pk_stage_direction_styles PRIMARY KEY (id), 
	CONSTRAINT fk_stage_direction_styles_script_id_script FOREIGN KEY(script_id) REFERENCES script (id)
);
CREATE TABLE user (
	id INTEGER NOT NULL, 
	username VARCHAR, 
	password VARCHAR, 
	is_admin BOOLEAN, 
	last_login DATETIME, 
	CONSTRAINT pk_user PRIMARY KEY (id)
);
INSERT INTO "user" VALUES(1,'smoke','$2b$12$fnYjfmnZQttJO.gpC194c.9SvKFm7UHAKTiQqG2wEtxewWlMZwyMG',1,'2026-12-17 01:18:06.880668');
CREATE TABLE user_settings (
	id INTEGER NOT NULL, 
	user_id INTEGER, 
	settings_type VARCHAR, 
	settings TEXT, 
	created_at DATETIME, 
	updated_at DATETIME, 
	CONSTRAINT pk_user_settings PRIMARY KEY (id), 
	CONSTRAINT fk_user_settings_user_id_user FOREIGN KEY(user_id) REFERENCES user (id)
);
CREATE INDEX ix_user_username ON user (username);
CREATE INDEX ix_showsession_user_id ON showsession (user_id);
CREATE INDEX ix_user_settings_user_id ON user_settings (user_id);
CREATE INDEX ix_user_settings_settings_type ON user_settings (settings_type);
CREATE INDEX ix_stage_direction_styles_script_id ON stage_direction_styles (script_id);
CREATE INDEX ix_sessions_user_id ON sessions (user_id);
CREATE INDEX ix_sessions_is_editor ON sessions (is_editor);
CREATE INDEX ix_script_lines_page ON script_lines (page);
CREATE INDEX ix_script_line_revision_association_line_id ON script_line_revision_association (line_id);
CREATE INDEX ix_script_line_revision_association_revision_id ON script_line_revision_association (revision_id);
CREATE INDEX ix_script_cue_association_cue_id ON script_cue_association (cue_id);
CREATE INDEX ix_script_cue_association_line_id ON script_cue_association (line_id);
CREATE INDEX ix_script_cue_association_revision_id ON script_cue_association (revision_id);
CREATE INDEX ix_script_line_cuts_line_part_id ON script_line_cuts (line_part_id);
CREATE INDEX ix_script_line_cuts_revision_id ON script_line_cuts (revision_id);
COMMIT;
