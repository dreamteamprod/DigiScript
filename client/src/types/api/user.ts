import type { StageDirectionStyle } from './script';

export interface User {
  id: number;
  username: string | null;
  is_admin: boolean | null;
  created_on: string | null;
  last_login: string | null;
  last_seen: string | null;
  requires_password_change: boolean;
  token_version: number;
}

/** The parts of a style that a user can override. `id` is the style being overridden. */
export type StageDirectionStyleSettings = Omit<StageDirectionStyle, 'script_id' | 'description'>;

/** A saved override. The server requires every field, so none of them can be null. */
export type StageDirectionOverrideSettings = {
  [K in keyof StageDirectionStyleSettings]: NonNullable<StageDirectionStyleSettings[K]>;
};

export interface StageDirectionStyleOverride {
  /** The override itself, not the style: see `settings.id` for that. */
  id: number;
  settings: StageDirectionOverrideSettings;
}

// Request bodies for the override endpoint: POST takes camelCase and names the style, while
// PATCH takes the override's own id and the stored (snake_case) setting keys.
export interface StageDirectionStyleOverrideCreate {
  styleId: number;
  bold: boolean;
  italic: boolean;
  underline: boolean;
  textFormat: string;
  textColour: string;
  enableBackgroundColour: boolean;
  backgroundColour: string;
}

export type StageDirectionStyleOverrideUpdate = Omit<StageDirectionOverrideSettings, 'id'> & {
  id: number;
};

export interface CueColourOverride {
  id: number;
  /** `settings.id` is the cue type being overridden; the outer `id` is the override itself. */
  settings: {
    id: number;
    colour: string;
  };
}

export interface UserSettings {
  enable_script_auto_save: boolean | null;
  script_auto_save_interval: number | null;
  cue_position_right: boolean | null;
  script_text_alignment: number;
  console_log_level: string;
  character_mru_sort: boolean;
  character_combined_dropdown: boolean;
  table_page_sizes: Record<string, number> | null;
  default_sd_text_colour: string | null;
  default_sd_background_colour: string | null;
  show_current_cue_footer: boolean;
}
