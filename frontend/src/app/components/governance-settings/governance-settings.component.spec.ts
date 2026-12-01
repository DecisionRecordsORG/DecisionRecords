import { ComponentFixture, TestBed } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatSnackBar } from '@angular/material/snack-bar';
import { HttpErrorResponse } from '@angular/common/http';
import { of, throwError } from 'rxjs';

import { GovernanceSettingsComponent } from './governance-settings.component';
import { AdminService } from '../../services/admin.service';
import { GovernanceResponse, GovernanceSettings } from '../../models/decision.model';

describe('GovernanceSettingsComponent', () => {
  let fixture: ComponentFixture<GovernanceSettingsComponent>;
  let component: GovernanceSettingsComponent;
  let adminService: jasmine.SpyObj<AdminService>;
  let snackBar: jasmine.SpyObj<MatSnackBar>;

  const defaults: GovernanceSettings = {
    status_change_authority: 'members', status_change_note_required: false, accepted_text_policy: 'editable'
  };

  function response(settings: GovernanceSettings, extra: Partial<GovernanceResponse> = {}): GovernanceResponse {
    return {
      settings,
      defaults,
      options: {
        status_change_authority: ['members', 'owner_and_stewards', 'stewards'],
        status_change_note_required: [true, false],
        accepted_text_policy: ['editable', 'locked']
      },
      ...extra
    };
  }

  async function create(): Promise<void> {
    await TestBed.configureTestingModule({
      imports: [GovernanceSettingsComponent, NoopAnimationsModule],
      providers: [
        { provide: AdminService, useValue: adminService },
        { provide: MatSnackBar, useValue: snackBar }
      ]
    }).compileComponents();
    fixture = TestBed.createComponent(GovernanceSettingsComponent);
    component = fixture.componentInstance;
    // The component's own imports provide the real snack bar; use the spy
    (component as any).snackBar = snackBar;
    fixture.detectChanges();
  }

  beforeEach(() => {
    adminService = jasmine.createSpyObj<AdminService>('AdminService', ['getGovernance', 'updateGovernance']);
    snackBar = jasmine.createSpyObj<MatSnackBar>('MatSnackBar', ['open']);
  });

  it('shows the three settings with the recommendation', async () => {
    adminService.getGovernance.and.returnValue(of(response(defaults)));
    await create();
    const text = (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ');

    expect(text).toContain("Who may change a decision's status");
    expect(text).toContain('Require a reason for every status change');
    expect(text).toContain('Agreed decisions');
    expect(text).toContain('Recommended for approvals');
    expect(text).toContain('reopen it');
    expect(component.hasChanges).toBeFalse();
  });

  it("says that under the owner setting an admin or a steward assigns the owner", async () => {
    adminService.getGovernance.and.returnValue(of(response(defaults)));
    await create();
    const owner = component.authorityChoices.find((choice) => choice.value === 'owner_and_stewards')!;
    expect(owner.explanation).toContain('The owner is assigned by an admin or a steward.');
    expect((fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' '))
      .toContain('The owner is assigned by an admin or a steward.');
  });

  it('sends only the settings that changed and confirms', async () => {
    adminService.getGovernance.and.returnValue(of(response(defaults)));
    const saved = { ...defaults, accepted_text_policy: 'locked' as const };
    adminService.updateGovernance.and.returnValue(of(response(saved, { changed: ['accepted_text_policy'], message: 'Decision rules saved' })));
    await create();

    component.settings!.accepted_text_policy = 'locked';
    expect(component.hasChanges).toBeTrue();
    component.save();

    expect(adminService.updateGovernance).toHaveBeenCalledWith({ accepted_text_policy: 'locked' });
    expect(snackBar.open).toHaveBeenCalledWith('Decision rules saved', 'Close', jasmine.anything());
    expect(component.hasChanges).toBeFalse();
  });

  it('says why when the rules cannot be read', async () => {
    adminService.getGovernance.and.returnValue(throwError(() => new HttpErrorResponse({
      status: 403, error: { error: 'Permission denied. Only admins can change the decision rules.' }
    })));
    await create();

    expect(fixture.nativeElement.querySelector('[data-testid="governance-error"]').textContent)
      .toContain('Only admins can change the decision rules');
    expect(fixture.nativeElement.querySelector('[data-testid="governance-save"]')).toBeNull();
  });
});
