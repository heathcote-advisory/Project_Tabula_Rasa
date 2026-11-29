import { useCallback, useEffect, useId, useRef, useState, type ReactNode } from 'react';
import { useQuery } from '@tanstack/react-query';
import type { UseFormReturn } from 'react-hook-form';
import { api, type Schemas } from '../../api/client';
import { resourceKey } from '../../api/query';
import { useEntity } from '../../app/context';
import { TextField } from '../concurrency/Fields';
import { FieldError, LoadingState, Notice } from '../../components/States';
import { FormSection } from '../../components/VisualPrimitives';
import { MapsAddress, type SelectedPlace } from './MapsAddress';
import type { MileageDraft } from './mileageForm';

export function MapsMileageFields({ form, children, allowRoundTrip }: { form: UseFormReturn<MileageDraft>; children: ReactNode; allowRoundTrip: boolean }) {
  const session = useEntity();
  const configuration = useQuery({ queryKey: resourceKey(session, 'mileage-maps'), queryFn: ({ signal }) => api.mileageMaps(session, signal), retry: false });
  const [origin, setOrigin] = useState<SelectedPlace>();
  const [destination, setDestination] = useState<SelectedPlace>();
  const [route, setRoute] = useState<Schemas['MileageRoute']>();
  const [busy, setBusy] = useState(false);
  const [googleContent, setGoogleContent] = useState(false);
  const [failure, setFailure] = useState(false);
  const [recordedEdited, setRecordedEdited] = useState(false);
  const generation = useRef(0);
  const request = useRef<AbortController | undefined>(undefined);
  const calculated = useRef<{ outbound?: string; returned?: string }>({});
  const roundTrip = allowRoundTrip && !!form.watch('round_trip');
  const [start, end, miles, returnMiles, reviewed] = form.watch(['start_location', 'destination', 'miles', 'return_miles', 'maps_reviewed']);
  const reviewErrorId = useId();
  const roundTripHintId = useId();
  const maps = configuration.data;
  useEffect(() => () => { generation.current += 1; request.current?.abort(); }, []);
  useEffect(() => {
    const subscription = form.watch((_, event) => {
      if (event.name !== 'round_trip') return;
      generation.current += 1;
      setBusy(false);
      setFailure(false);
      setRoute(previous => previous ? { ...previous, return_miles: null, error_code: null } : previous);
      calculated.current.returned = undefined;
      form.setValue('maps_reviewed', false);
    });
    return () => subscription.unsubscribe();
  }, [form]);
  const resetRoute = useCallback(() => {
    generation.current += 1; setBusy(false); setRoute(undefined); setFailure(false);
    // Clear only unchanged provisional calculations; preserve user-entered miles.
    if (calculated.current.outbound !== undefined && form.getValues('miles') === calculated.current.outbound) form.setValue('miles', '', { shouldDirty: true });
    if (calculated.current.returned !== undefined && form.getValues('return_miles') === calculated.current.returned) form.setValue('return_miles', '', { shouldDirty: true });
    calculated.current = {}; form.setValue('maps_reviewed', false);
  }, [form]);
  const clearOrigin = useCallback(() => { setOrigin(undefined); resetRoute(); }, [resetRoute]);
  const clearDestination = useCallback(() => { setDestination(undefined); resetRoute(); }, [resetRoute]);
  const selectOrigin = useCallback((place: SelectedPlace) => { setOrigin(place); resetRoute(); setGoogleContent(true);
    form.setValue('start_location', place.text, { shouldDirty: true }); }, [form, resetRoute]);
  const selectDestination = useCallback((place: SelectedPlace) => { setDestination(place); resetRoute(); setGoogleContent(true);
    form.setValue('destination', place.text, { shouldDirty: true }); }, [form, resetRoute]);
  const reviewAgain = () => form.setValue('maps_reviewed', false);
  const recordedChanged = () => { setRecordedEdited(true); reviewAgain(); };
  async function calculate() {
    if (!origin || !destination || busy) return;
    const current = ++generation.current;
    request.current?.abort();
    request.current = new AbortController();
    setBusy(true); setFailure(false); setRoute(undefined); reviewAgain();
    try {
      const result = await api.calculateMileageRoute(session, { origin_place_id: origin.placeId, destination_place_id: destination.placeId, round_trip: roundTrip }, request.current.signal);
      if (current !== generation.current) return;
      setRoute(result);
      if (result.outbound_miles) {
        form.setValue('miles', result.outbound_miles, { shouldDirty: true });
        calculated.current.outbound = result.outbound_miles; setGoogleContent(true);
      }
      if (roundTrip && result.return_miles) {
        form.setValue('return_miles', result.return_miles, { shouldDirty: true }); calculated.current.returned = result.return_miles;
      }
    } catch { if (current === generation.current) setFailure(true); }
    finally { if (current === generation.current) setBusy(false); }
  }
  const error = form.getFieldState('maps_reviewed', form.formState).error?.message;
  const routeCurrent = !!route?.outbound_miles && (!roundTrip || !!route.return_miles);
  const previousStart = origin?.text ?? form.formState.defaultValues?.start_location;
  const previousEnd = destination?.text ?? form.formState.defaultValues?.destination;
  const recordedMismatch = recordedEdited && Boolean(
    (previousStart && start !== previousStart) || (previousEnd && end !== previousEnd),
  );
  const routeFailed = Boolean(route?.error_code || failure);
  const reviewNeeded = (googleContent || (maps?.browser_api_key && recordedMismatch)) && !reviewed;
  const reviewTitle = 'Review recorded locations and mileage';
  const routeFailureMessage = route?.error_code === 'quota' ? 'Google Maps quota has been reached.'
    : route?.error_code === 'no_route' ? 'Google Maps did not return a usable route.' : 'Google Maps routing is unavailable.';
  return <><FormSection title="Route and mileage" description="Enter locations and mileage manually or review optional Maps suggestions.">
    {maps?.browser_api_key && <><MapsAddress browserKey={maps.browser_api_key} regionCode={maps.region_code ?? null} label="Starting location lookup" onSelect={selectOrigin} onClear={clearOrigin} />
      <MapsAddress browserKey={maps.browser_api_key} regionCode={maps.region_code ?? null} label="Destination lookup" onSelect={selectDestination} onClear={clearDestination} />
      <p className="muted routeGuidance">Google suggestions are used for route lookup. Review or edit the location text to record below.</p></>}
    <TextField form={form} name="start_location" label="Starting location" onChange={recordedChanged} />
    <TextField form={form} name="destination" label="Destination" onChange={recordedChanged} />
    <div className="routeControls">
      {maps?.browser_api_key && maps.routes_available ? <>
        <button type="button" disabled={busy || !origin || !destination || origin.placeId === destination.placeId}
          onClick={() => void calculate()}>Calculate mileage</button>
        {busy && <p role="status">Calculating mileage…</p>}
        {!busy && !routeCurrent && !routeFailed && <p role="status">Current mileage has not been compared with this route. Enter or review miles manually, or calculate mileage.</p>}
      </> : configuration.isPending ? <LoadingState label="Checking Maps availability…" />
        : configuration.isError || maps?.browser_api_key
          ? <Notice severity="warning" title="Maps routing unavailable"><p>Enter locations and mileage manually.</p></Notice>
          : <p className="muted">Google Maps lookup or routing is unavailable. Enter locations and mileage manually.</p>}
    </div>
    <TextField form={form} name="miles" label="Business miles" inputMode="decimal" onChange={reviewAgain} />
    {allowRoundTrip && <div className="field roundTripControl">
      <label className="checkbox"><input type="checkbox" aria-describedby={roundTripHintId} {...form.register('round_trip', {
        onChange: () => { if (form.getValues('round_trip')) form.setValue('return_miles', form.getValues('miles')); },
      })} /> Round trip</label>
      <p id={roundTripHintId} className="fieldHint">A round trip saves two independent trips with reversed locations. Review both distances before saving.</p>
    </div>}
    {roundTrip && <TextField form={form} name="return_miles" label="Return business miles" inputMode="decimal" onChange={reviewAgain} />}
    {routeFailed && <Notice className="formSpan" severity={route?.outbound_miles ? 'warning' : 'error'} title="Mileage calculation incomplete">
      <p>{route?.outbound_miles && `Outbound mileage was calculated (${route.outbound_miles} mi), but the return route failed. `}
        {routeFailureMessage} Enter miles manually or try Calculate mileage again.</p>
    </Notice>}
    <p className="srOnly" role="status" aria-live="polite">{reviewNeeded ? reviewTitle : ''}</p>
    {reviewNeeded && <Notice className="formSpan" severity="warning" title={reviewTitle} announce={false}
      details={<>
        <dl className="mileageReviewDetails">
          {origin && <div><dt>Selected start</dt><dd>{origin.text}</dd></div>}
          {destination && <div><dt>Selected destination</dt><dd>{destination.text}</dd></div>}
          {start && <div><dt>Recorded start</dt><dd>{start}</dd></div>}
          {end && <div><dt>Recorded destination</dt><dd>{end}</dd></div>}
          {route?.outbound_miles && <div><dt>Calculated outbound</dt><dd>{route.outbound_miles} mi</dd></div>}
          {roundTrip && route?.return_miles && <div><dt>Calculated return</dt><dd>{route.return_miles} mi</dd></div>}
          {miles && <div><dt>Business miles entered</dt><dd>{miles} mi</dd></div>}
          {roundTrip && returnMiles && <div><dt>Return miles entered</dt><dd>{returnMiles} mi</dd></div>}
        </dl>
        {!googleContent && <button type="button" onClick={() => { setRecordedEdited(false); form.setFocus('miles'); }}>Dismiss mileage reminder</button>}
      </>}>
      <p>{recordedMismatch && 'The recorded location changed. '}Check that the recorded addresses and miles reflect the trip.
        {googleContent && ' Confirm your review before saving.'}</p>
    </Notice>}
    {googleContent && <div className="formSpan field">
      <p role="note" translate="no" aria-label="Google Maps attribution">Google Maps</p>
      <label className="checkbox"><input type="checkbox" aria-invalid={Boolean(error)} aria-describedby={error ? reviewErrorId : undefined}
        {...form.register('maps_reviewed', {
          validate: value => !googleContent || value === true || 'Review and confirm the recorded locations and mileage before saving.',
        })} /> I reviewed the recorded locations and mileage</label>
      {error && <FieldError id={reviewErrorId}>{error}</FieldError>}
    </div>}
    </FormSection>
    {children}
  </>;
}
