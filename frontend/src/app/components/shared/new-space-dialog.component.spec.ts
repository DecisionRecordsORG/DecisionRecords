import { ComponentFixture, TestBed, fakeAsync, tick } from '@angular/core/testing';
import { NoopAnimationsModule } from '@angular/platform-browser/animations';
import { MatDialog, MatDialogRef } from '@angular/material/dialog';
import { HttpErrorResponse } from '@angular/common/http';
import { Subject, of, throwError } from 'rxjs';

import { NewSpaceDialogComponent, openNewSpaceDialog, withNewSpace } from './new-space-dialog.component';
import { SpaceService } from '../../services/space.service';
import { Space } from '../../models/decision.model';

describe('NewSpaceDialogComponent', () => {
  let fixture: ComponentFixture<NewSpaceDialogComponent>;
  let component: NewSpaceDialogComponent;
  let spaceService: jasmine.SpyObj<SpaceService>;
  let dialogRef: jasmine.SpyObj<MatDialogRef<NewSpaceDialogComponent>>;

  const created: Space = {
    id: 12, tenant_id: 1, name: 'Suppliers', description: 'Contracts and reviews', is_default: false,
    visibility_policy: 'tenant_visible', created_by_id: 1, created_at: '2026-12-18T00:00:00Z'
  };

  function el(testId: string): HTMLElement | null {
    return fixture.nativeElement.querySelector(`[data-testid="${testId}"]`);
  }

  function submitButton(): HTMLButtonElement {
    return el('new-space-submit') as HTMLButtonElement;
  }

  function type(testId: string, value: string): void {
    const input = el(testId) as HTMLInputElement | HTMLTextAreaElement;
    input.value = value;
    input.dispatchEvent(new Event('input'));
    fixture.detectChanges();
  }

  function text(): string {
    return (fixture.nativeElement as HTMLElement).textContent!.replace(/\s+/g, ' ');
  }

  beforeEach(async () => {
    spaceService = jasmine.createSpyObj<SpaceService>('SpaceService', ['createSpace']);
    dialogRef = jasmine.createSpyObj<MatDialogRef<NewSpaceDialogComponent>>('MatDialogRef', ['close']);
    await TestBed.configureTestingModule({
      imports: [NewSpaceDialogComponent, NoopAnimationsModule],
      providers: [
        { provide: SpaceService, useValue: spaceService },
        { provide: MatDialogRef, useValue: dialogRef }
      ]
    }).compileComponents();
    fixture = TestBed.createComponent(NewSpaceDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
  });

  it('has the title, the two fields, the hint and the two buttons', () => {
    expect(text()).toContain('New space');
    const labels = Array.from(fixture.nativeElement.querySelectorAll('mat-label')).map((label: any) => label.textContent.trim());
    expect(labels).toEqual(['Name', 'Description']);
    expect(text()).toContain('What belongs in this space? People and AI agents choose a space by this.');
    expect(el('new-space-cancel')?.textContent?.trim()).toBe('Cancel');
    expect(submitButton().textContent?.trim()).toBe('Create space');
  });

  it('needs a name before it can create', () => {
    expect(submitButton().disabled).toBeTrue();

    type('new-space-name', '   ');
    (el('new-space-name') as HTMLInputElement).dispatchEvent(new Event('blur'));
    fixture.detectChanges();
    expect(submitButton().disabled).toBeTrue();
    expect(text()).toContain('Enter a name for the space.');

    component.submit();
    expect(spaceService.createSpace).not.toHaveBeenCalled();

    // Any name with something in it besides spaces is fine
    type('new-space-name', 'Product');
    expect(submitButton().disabled).toBeFalse();
    expect(text()).not.toContain('Enter a name for the space.');
    expect(fixture.nativeElement.querySelector('.mat-form-field-invalid')).toBeNull();
  });

  it('creates the space with the trimmed name and description and closes with it', fakeAsync(() => {
    spaceService.createSpace.and.returnValue(of(created));
    type('new-space-name', '  Suppliers ');
    type('new-space-description', ' Contracts and reviews ');

    submitButton().click();
    tick();

    expect(spaceService.createSpace).toHaveBeenCalledWith({ name: 'Suppliers', description: 'Contracts and reviews' });
    expect(dialogRef.close).toHaveBeenCalledWith(created);
  }));

  it('sends no description when none was given', fakeAsync(() => {
    spaceService.createSpace.and.returnValue(of(created));
    type('new-space-name', 'Suppliers');

    component.submit();
    tick();

    expect(spaceService.createSpace).toHaveBeenCalledWith({ name: 'Suppliers' });
  }));

  it('shows the server\'s reason when the space is refused and stays open', fakeAsync(() => {
    spaceService.createSpace.and.returnValue(throwError(() => new HttpErrorResponse({
      status: 400, error: { error: 'A space with this name already exists' }
    })));
    type('new-space-name', 'General');

    submitButton().click();
    tick();
    fixture.detectChanges();

    expect(el('new-space-error')?.querySelector('span')?.textContent?.trim()).toBe('A space with this name already exists');
    expect(el('new-space-error')?.getAttribute('role')).toBe('alert');
    expect(dialogRef.close).not.toHaveBeenCalled();
    expect(submitButton().disabled).toBeFalse();

    // Changing the name clears the reason
    type('new-space-name', 'General purchasing');
    expect(el('new-space-error')).toBeNull();
  }));

  it('says something plain when the server gives no reason', fakeAsync(() => {
    spaceService.createSpace.and.returnValue(throwError(() => new HttpErrorResponse({ status: 502, error: '<html>' })));
    type('new-space-name', 'Suppliers');

    component.submit();
    tick();
    fixture.detectChanges();

    expect(el('new-space-error')?.querySelector('span')?.textContent?.trim()).toBe('The space could not be created. Try again.');
  }));

  it('cannot be closed with Escape or a click beside it while the space is being created', fakeAsync(() => {
    const pending = new Subject<Space>();
    spaceService.createSpace.and.returnValue(pending);
    type('new-space-name', 'General');
    expect(dialogRef.disableClose).toBeFalsy();

    component.submit();
    fixture.detectChanges();
    expect(dialogRef.disableClose).toBeTrue();
    expect((el('new-space-cancel') as HTMLButtonElement).disabled).toBeTrue();

    // Refused: it can be closed again
    pending.error(new HttpErrorResponse({ status: 400, error: { error: 'A space with this name already exists' } }));
    tick();
    expect(dialogRef.disableClose).toBeFalse();
  }));

  it('cannot be sent twice while the first request is under way', () => {
    const pending = new Subject<Space>();
    spaceService.createSpace.and.returnValue(pending);
    type('new-space-name', 'Suppliers');

    component.submit();
    component.submit();
    fixture.detectChanges();

    expect(spaceService.createSpace).toHaveBeenCalledTimes(1);
    expect(submitButton().disabled).toBeTrue();
  });

  it('stays closable after a space is created', fakeAsync(() => {
    spaceService.createSpace.and.returnValue(of(created));
    type('new-space-name', 'Suppliers');

    component.submit();
    tick();

    expect(dialogRef.close).toHaveBeenCalledWith(created);
  }));

  it('closes with nothing on Cancel', () => {
    (el('new-space-cancel') as HTMLButtonElement).click();
    expect(dialogRef.close).toHaveBeenCalledWith();
  });
});

describe('openNewSpaceDialog', () => {
  function fakeDialog(result: Space | undefined) {
    return jasmine.createSpyObj<MatDialog>('MatDialog', { open: { afterClosed: () => of(result) } as any });
  }

  it('lets the dialog put focus back itself when no place is given', () => {
    const dialog = fakeDialog(undefined);
    openNewSpaceDialog(dialog).subscribe();

    expect(dialog.open.calls.mostRecent().args[1]).toEqual(jasmine.objectContaining({ restoreFocus: true }));
  });

  it('puts focus where it is told once the dialog has closed, created or not', () => {
    for (const result of [undefined, { id: 1 } as Space]) {
      const dialog = fakeDialog(result);
      const returnFocus = jasmine.createSpy('returnFocus');
      let closedWith: Space | undefined | null = null;

      openNewSpaceDialog(dialog, returnFocus).subscribe(space => (closedWith = space));

      expect(dialog.open.calls.mostRecent().args[1]).toEqual(jasmine.objectContaining({ restoreFocus: false }));
      expect(returnFocus).toHaveBeenCalledTimes(1);
      expect(closedWith as Space | undefined | null).toEqual(result);
    }
  });
});

describe('withNewSpace', () => {
  const space = (id: number, name: string, is_default = false): Space => ({
    id, tenant_id: 1, name, description: null, is_default, visibility_policy: 'tenant_visible',
    created_by_id: null, created_at: ''
  });

  it('puts the new space in the order the server uses: the default first, then by name', () => {
    const spaces = [space(1, 'General', true), space(2, 'Product'), space(3, 'Volunteers')];
    expect(withNewSpace(spaces, space(4, 'Suppliers')).map(s => s.id)).toEqual([1, 2, 4, 3]);
  });

  it('does not add a space twice', () => {
    const spaces = [space(1, 'General', true)];
    expect(withNewSpace(spaces, space(1, 'General', true))).toBe(spaces);
  });
});
