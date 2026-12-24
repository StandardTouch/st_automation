import { describe, it, expect, vi, beforeEach } from 'vitest';

const callApi = vi.fn().mockResolvedValue({});
vi.mock('../src/api/client', () => ({ callApi: (...a) => callApi(...a) }));

import { recruitmentApi } from '../src/api/recruitmentApi';
import { offerLetterApi } from '../src/api/offerLetterApi';

beforeEach(() => callApi.mockClear());

describe('onboarding API calls send the real choices', () => {
  it('defaults every step on', () => {
    recruitmentApi.onboardCandidate('A1');
    expect(callApi).toHaveBeenCalledWith('st_automation.api.recruitment.onboard_candidate', { applicant_id: 'A1', assign_leaves: 1, create_user: 1, assign_department: 1, leave_policy: undefined });
  });
  it('turns a step off only when it is explicitly false', () => {
    recruitmentApi.onboardCandidate('A1', { assign_leaves: false, create_user: true, assign_department: false, leave_policy: 'LP' });
    expect(callApi.mock.calls[0][1]).toEqual({ applicant_id: 'A1', assign_leaves: 0, create_user: 1, assign_department: 0, leave_policy: 'LP' });
  });
  it('the offer-letter route sends them too', () => {
    offerLetterApi.onboardFromOffer('OFF-1', { create_user: false });
    expect(callApi.mock.calls[0]).toEqual(['st_automation.api.offer_letter.onboard_from_offer', { offer_name: 'OFF-1', assign_leaves: 1, create_user: 0, assign_department: 1, leave_policy: undefined }]);
  });
  it('has no duplicate onboardCandidate left to override the new one', async () => {
    const src = (await import('node:fs')).readFileSync(new URL('../src/api/recruitmentApi.js', import.meta.url), 'utf8');
    expect(src.match(/onboardCandidate:/g)).toHaveLength(1);
  });
});
