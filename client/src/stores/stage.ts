import { defineStore } from 'pinia';
import log from 'loglevel';
import { makeURL } from '@/js/utils';
import { toast } from '@/js/toast';
import { sendWrite } from '@/js/sendWrite';
import type {
  Crew,
  CrewAssignment,
  SceneryType,
  Scenery,
  SceneryAllocation,
  PropType,
  Props,
  PropsAllocation,
} from '@/types/api/stage';

export const useStageStore = defineStore('stage', {
  state: () => ({
    crewList: [] as Crew[],
    crewAssignments: [] as CrewAssignment[],
    sceneryTypes: [] as SceneryType[],
    sceneryList: [] as Scenery[],
    sceneryAllocations: [] as SceneryAllocation[],
    propTypes: [] as PropType[],
    propsList: [] as Props[],
    propsAllocations: [] as PropsAllocation[],
  }),

  getters: {
    crewById: (state) => (id: number | null) =>
      id == null ? null : (state.crewList.find((c) => c.id === id) ?? null),

    sceneryById: (state) => (id: number | null) =>
      id == null ? null : (state.sceneryList.find((s) => s.id === id) ?? null),

    sceneryTypeById: (state) => (id: number | null) =>
      id == null ? null : (state.sceneryTypes.find((t) => t.id === id) ?? null),

    propById: (state) => (id: number | null) =>
      id == null ? null : (state.propsList.find((p) => p.id === id) ?? null),

    propTypeById: (state) => (id: number | null) =>
      id == null ? null : (state.propTypes.find((t) => t.id === id) ?? null),

    sceneryTypesDict: (state) =>
      Object.fromEntries(state.sceneryTypes.map((t) => [t.id, t])) as Record<number, SceneryType>,

    propTypesDict: (state) =>
      Object.fromEntries(state.propTypes.map((t) => [t.id, t])) as Record<number, PropType>,

    propsAllocationsByItem: (state) => {
      const result: Record<number, PropsAllocation[]> = {};
      state.propsAllocations.forEach((alloc) => {
        if (!result[alloc.props_id]) result[alloc.props_id] = [];
        result[alloc.props_id].push(alloc);
      });
      return result;
    },

    sceneryAllocationsByItem: (state) => {
      const result: Record<number, SceneryAllocation[]> = {};
      state.sceneryAllocations.forEach((alloc) => {
        if (!result[alloc.scenery_id]) result[alloc.scenery_id] = [];
        result[alloc.scenery_id].push(alloc);
      });
      return result;
    },

    crewAssignmentsByProp: (state) => {
      const result: Record<number, CrewAssignment[]> = {};
      state.crewAssignments.forEach((a) => {
        if (a.prop_id != null) {
          if (!result[a.prop_id]) result[a.prop_id] = [];
          result[a.prop_id].push(a);
        }
      });
      return result;
    },

    crewAssignmentsByScenery: (state) => {
      const result: Record<number, CrewAssignment[]> = {};
      state.crewAssignments.forEach((a) => {
        if (a.scenery_id != null) {
          if (!result[a.scenery_id]) result[a.scenery_id] = [];
          result[a.scenery_id].push(a);
        }
      });
      return result;
    },

    crewAssignmentsByCrew: (state) => {
      const result: Record<number, CrewAssignment[]> = {};
      state.crewAssignments.forEach((a) => {
        if (!result[a.crew_id]) result[a.crew_id] = [];
        result[a.crew_id].push(a);
      });
      return result;
    },

    crewAssignmentsByScene: (state) => {
      const result: Record<number, CrewAssignment[]> = {};
      state.crewAssignments.forEach((a) => {
        if (!result[a.scene_id]) result[a.scene_id] = [];
        result[a.scene_id].push(a);
      });
      return result;
    },
  },

  actions: {
    async getCrewList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/crew'));
      if (response.ok) {
        const data = await response.json();
        this.crewList = data.crew;
        return true;
      } else {
        log.error('Unable to get crew list');
        return false;
      }
    },

    async addCrewMember(crewMember: Partial<Crew>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/crew'),
          method: 'POST',
          body: { firstName: crewMember.first_name, lastName: crewMember.last_name },
          success: 'Added new crew member!',
          failure: 'Unable to add new crew member',
        },
        () => this.getCrewList()
      );
    },

    async updateCrewMember(crewMember: Partial<Crew>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/crew'),
          method: 'PATCH',
          body: {
            id: crewMember.id,
            firstName: crewMember.first_name,
            lastName: crewMember.last_name,
          },
          success: 'Updated crew member!',
          failure: 'Unable to edit crew member',
        },
        () => this.getCrewList()
      );
    },

    async deleteCrewMember(crewId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(crewId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/crew')}?${params}`,
          method: 'DELETE',
          success: 'Deleted crew member!',
          failure: 'Unable to delete crew member',
        },
        () => this.getCrewList()
      );
    },

    async getSceneryTypes(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/scenery/types'));
      if (response.ok) {
        const data = await response.json();
        this.sceneryTypes = data.scenery_types;
        return true;
      } else {
        log.error('Unable to get scenery types');
        return false;
      }
    },

    async addSceneryType(sceneryType: Partial<SceneryType>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/scenery/types'),
          method: 'POST',
          body: sceneryType,
          success: 'Added new scenery type!',
          failure: 'Unable to add new scenery type',
        },
        () => this.getSceneryTypes()
      );
    },

    async updateSceneryType(sceneryType: Partial<SceneryType>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/scenery/types'),
          method: 'PATCH',
          body: sceneryType,
          success: 'Updated scenery type!',
          failure: 'Unable to edit scenery type',
        },
        () => this.getSceneryTypes()
      );
    },

    async deleteSceneryType(sceneryTypeId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(sceneryTypeId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/scenery/types')}?${params}`,
          method: 'DELETE',
          success: 'Deleted scenery type!',
          failure: 'Unable to delete scenery type',
        },
        () => this.getSceneryTypes(),
        () => this.getSceneryList()
      );
    },

    async getSceneryList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/scenery'));
      if (response.ok) {
        const data = await response.json();
        this.sceneryList = data.scenery;
        return true;
      } else {
        log.error('Unable to get scenery list');
        return false;
      }
    },

    async addScenery(scenery: Partial<Scenery>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/scenery'),
          method: 'POST',
          body: scenery,
          success: 'Added new scenery!',
          failure: 'Unable to add new scenery',
        },
        () => this.getSceneryList()
      );
    },

    async updateScenery(scenery: Partial<Scenery>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/scenery'),
          method: 'PATCH',
          body: scenery,
          success: 'Updated scenery!',
          failure: 'Unable to edit scenery',
        },
        () => this.getSceneryList()
      );
    },

    async deleteScenery(sceneryId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(sceneryId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/scenery')}?${params}`,
          method: 'DELETE',
          success: 'Deleted scenery!',
          failure: 'Unable to delete scenery',
        },
        () => this.getSceneryList()
      );
    },

    async getPropTypes(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/props/types'));
      if (response.ok) {
        const data = await response.json();
        this.propTypes = data.prop_types;
        return true;
      } else {
        log.error('Unable to get prop types');
        return false;
      }
    },

    async addPropType(propType: Partial<PropType>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/props/types'),
          method: 'POST',
          body: propType,
          success: 'Added new prop type!',
          failure: 'Unable to add new prop type',
        },
        () => this.getPropTypes()
      );
    },

    async updatePropType(propType: Partial<PropType>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/props/types'),
          method: 'PATCH',
          body: propType,
          success: 'Updated prop type!',
          failure: 'Unable to edit prop type',
        },
        () => this.getPropTypes()
      );
    },

    async deletePropType(propTypeId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(propTypeId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/props/types')}?${params}`,
          method: 'DELETE',
          success: 'Deleted prop type!',
          failure: 'Unable to delete prop type',
        },
        () => this.getPropTypes(),
        () => this.getPropsList()
      );
    },

    async getPropsList(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/props'));
      if (response.ok) {
        const data = await response.json();
        this.propsList = data.props;
        return true;
      } else {
        log.error('Unable to get props list');
        return false;
      }
    },

    async addProp(prop: Partial<Props>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/props'),
          method: 'POST',
          body: prop,
          success: 'Added new prop!',
          failure: 'Unable to add new prop',
        },
        () => this.getPropsList()
      );
    },

    async updateProp(prop: Partial<Props>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/props'),
          method: 'PATCH',
          body: prop,
          success: 'Updated prop!',
          failure: 'Unable to edit prop',
        },
        () => this.getPropsList()
      );
    },

    async deleteProp(propId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(propId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/props')}?${params}`,
          method: 'DELETE',
          success: 'Deleted prop!',
          failure: 'Unable to delete prop',
        },
        () => this.getPropsList()
      );
    },

    async getPropsAllocations(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/props/allocations'));
      if (response.ok) {
        const data = await response.json();
        this.propsAllocations = data.allocations;
        return true;
      } else {
        log.error('Unable to get props allocations');
        return false;
      }
    },

    async addPropsAllocation(allocation: Partial<PropsAllocation>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/props/allocations'),
          method: 'POST',
          body: allocation,
          success: 'Added prop allocation!',
          failure: 'Unable to add prop allocation',
        },
        () => this.getPropsAllocations()
      );
    },

    async deletePropsAllocation(allocationId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(allocationId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/props/allocations')}?${params}`,
          method: 'DELETE',
          success: 'Deleted prop allocation!',
          failure: 'Unable to delete prop allocation',
        },
        () => this.getPropsAllocations()
      );
    },

    async getSceneryAllocations(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/scenery/allocations'));
      if (response.ok) {
        const data = await response.json();
        this.sceneryAllocations = data.allocations;
        return true;
      } else {
        log.error('Unable to get scenery allocations');
        return false;
      }
    },

    async addSceneryAllocation(allocation: Partial<SceneryAllocation>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/scenery/allocations'),
          method: 'POST',
          body: allocation,
          success: 'Added scenery allocation!',
          failure: 'Unable to add scenery allocation',
        },
        () => this.getSceneryAllocations()
      );
    },

    async deleteSceneryAllocation(allocationId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(allocationId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/scenery/allocations')}?${params}`,
          method: 'DELETE',
          success: 'Deleted scenery allocation!',
          failure: 'Unable to delete scenery allocation',
        },
        () => this.getSceneryAllocations()
      );
    },

    async getCrewAssignments(): Promise<boolean> {
      const response = await fetch(makeURL('/api/v1/show/stage/crew/assignments'));
      if (response.ok) {
        const data = await response.json();
        this.crewAssignments = data.assignments;
        return true;
      } else {
        log.error('Unable to get crew assignments');
        return false;
      }
    },

    async addCrewAssignment(assignment: Partial<CrewAssignment>): Promise<boolean> {
      return sendWrite(
        {
          url: makeURL('/api/v1/show/stage/crew/assignments'),
          method: 'POST',
          body: assignment,
          success: 'Added crew assignment!',
          failure: 'Unable to add crew assignment',
        },
        () => this.getCrewAssignments()
      );
    },

    async deleteCrewAssignment(assignmentId: number): Promise<boolean> {
      const params = new URLSearchParams({ id: String(assignmentId) });
      return sendWrite(
        {
          url: `${makeURL('/api/v1/show/stage/crew/assignments')}?${params}`,
          method: 'DELETE',
          success: 'Deleted crew assignment!',
          failure: 'Unable to delete crew assignment',
        },
        () => this.getCrewAssignments()
      );
    },
  },
});
