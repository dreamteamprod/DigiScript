import type { LineUid, PartUid } from './yjsSnapshot';

/** Tests make up readable uids; these give them the brand that production reads off the doc. */
export const asLineUid = (uid: string): LineUid => uid as LineUid;
export const asPartUid = (uid: string): PartUid => uid as PartUid;
