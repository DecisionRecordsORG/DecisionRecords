import { DecisionPageMessageService } from './decision-page-message.service';

describe('DecisionPageMessageService', () => {
  it('gives the message once, to the decision it was left for', () => {
    const service = new DecisionPageMessageService();
    service.set(42, 'Changes saved');
    expect(service.take(42)).toBe('Changes saved');
    expect(service.take(42)).toBeNull();
  });

  it('gives nothing to another decision and clears the message', () => {
    const service = new DecisionPageMessageService();
    service.set(42, 'Changes saved');
    expect(service.take(7)).toBeNull();
    expect(service.take(42)).toBeNull();
  });
});
