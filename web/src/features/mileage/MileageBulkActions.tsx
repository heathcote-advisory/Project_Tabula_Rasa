import { useQuery } from '@tanstack/react-query';
import { api, type Schemas } from '../../api/client';
import { resourceKey } from '../../api/query';
import { useEntity } from '../../app/context';
import { activeChoices } from '../concurrency/useReferenceChoices';
import { BulkSelectField, BulkTagsField, BulkTextField } from '../workflows/BulkFields';
import { sharedValue } from '../workflows/sharedValue';
import { mileageTotal } from './mileageTotal';
import { RecordBulkActions } from '../workflows/RecordBulkActions';
import type { RecordBulkState } from '../workflows/useRecordBulk';

type Trip = Schemas['Mileage'];
type Changes = Schemas['MileageBulkChanges'];
const textFields = { business_purpose: 'Business purpose', start_location: 'Starting location', destination: 'Destination' } as const;
const labels = { ...textFields, vehicle_id: 'Vehicle', tag_ids: 'Tags' };

export function MileageBulkActions({ bulk, tags, loadingTags, tagsError, download }: {
  bulk: RecordBulkState<Trip>; tags: { id: string; name: string; active: boolean }[]; loadingTags: boolean; tagsError: unknown; download: (rows: Trip[]) => void;
}) {
  const session = useEntity();
  const vehicles = useQuery({ queryKey: resourceKey(session, 'vehicles'), queryFn: ({ signal }) => api.vehicles(session, signal) });
  const vehicle = sharedValue(bulk.selected.map(row => ({ id: row.vehicle_id ?? '', label: row.vehicle })),
    (a, b) => a.id === b.id && (Boolean(a.id) || a.label === b.label));
  return <RecordBulkActions<Trip, Changes> bulk={bulk} records="mileage trips" labels={labels}
    hint="Changing recorded locations leaves the trip distance as recorded."
    loading={loadingTags || vehicles.isPending} error={tagsError ?? vehicles.error ?? undefined}
    valid={changes => (Object.keys(textFields) as (keyof typeof textFields)[]).every(field => changes[field] === undefined || changes[field].trim() !== '')}
    fields={(changes, set) => <>
      {(Object.keys(textFields) as (keyof typeof textFields)[]).map(field => <BulkTextField key={field} label={textFields[field]}
        current={sharedValue(bulk.selected.map(row => row[field]))} value={changes[field]} set={value => set(field, value)} />)}
      <BulkSelectField label="Vehicle" current={vehicle?.id} value={changes.vehicle_id ?? undefined}
        options={activeChoices(vehicles.data?.items ?? [], [vehicle?.id])} emptyLabel="No vehicle"
        set={value => set('vehicle_id', value)} />
      {vehicle && !vehicle.id && vehicle.label && <p>Recorded historical vehicle label: {vehicle.label}</p>}
      <BulkTagsField rows={bulk.selected} options={tags} value={changes.tag_ids} set={value => set('tag_ids', value)} />
    </>}
    update={(selection, changes) => api.bulkUpdateMileage(session, { ...selection, changes })}
    remove={selection => api.bulkDeleteMileage(session, selection)} download={download}
    reviewDelete={rows => <>{rows.length} mileage trips totaling {mileageTotal(rows)} business miles will be permanently deleted.</>} />;
}
