export interface Show {
  id: number;
  name: string | null;
  start_date: string | null;
  end_date: string | null;
  created_at: string | null;
  edited_at: string | null;
  first_act_id: number | null;
  current_session_id: number | null;
  script_mode: number;
}

export interface Cast {
  id: number;
  show_id: number | null;
  first_name: string | null;
  last_name: string | null;
  character_list: Character[];
}

export interface Character {
  id: number;
  show_id: number | null;
  played_by: number | null;
  name: string | null;
  description: string | null;
  cast_member: { id: number; first_name: string | null; last_name: string | null } | null;
}

export interface CharacterGroup {
  id: number;
  show_id: number | null;
  name: string | null;
  description: string | null;
  characters: number[];
}

// first_scene, next_act, and previous_act are serialized as IDs by the marshmallow schema
export interface Act {
  id: number;
  show_id: number | null;
  name: string | null;
  interval_after: boolean | null;
  first_scene: number | null;
  next_act: number | null;
  previous_act: number | null;
}

// act, next_scene, and previous_scene are serialized as IDs by the marshmallow schema
export interface Scene {
  id: number;
  show_id: number | null;
  act: number | null;
  name: string | null;
  next_scene: number | null;
  previous_scene: number | null;
}

// Request bodies. The API reads different keys from the ones it serialises, so these are
// deliberately not derived from the response types above. `id` is optional because creating
// (POST) and updating (PATCH) share one type; the server rejects an update without it.

export interface CastPayload {
  id?: number | null;
  firstName: string;
  lastName: string;
}

export interface CharacterPayload {
  id?: number | null;
  name: string;
  description: string;
  played_by: number | null;
}

export interface CharacterGroupPayload {
  id?: number | null;
  name: string;
  description: string;
  characters: number[];
}

export interface ActPayload {
  id?: number | null;
  name: string;
  interval_after: boolean;
  previous_act_id: number | null;
}

export interface ScenePayload {
  scene_id?: number | null;
  name: string;
  act_id: number | null;
  previous_scene_id: number | null;
}

export interface FirstScenePayload {
  act_id: number | null;
  scene_id: number | null;
}

export interface SessionTagPayload {
  id?: number | null;
  tag: string;
  colour: string;
}
