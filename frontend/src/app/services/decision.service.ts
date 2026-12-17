import { Injectable } from '@angular/core';
import { HttpClient } from '@angular/common/http';
import { Observable, Subject } from 'rxjs';
import {
  CreationRules,
  Decision,
  DecisionComment,
  DecisionHistory,
  DecisionReference,
  DecisionRelationshipCatalog,
  DecisionStatus,
  StatusChangeResponse,
  StatusRules,
  TenantMember,
  UndoSupersedeResponse,
} from '../models/decision.model';

export interface DecisionRelationshipInput {
  target_decision_id: number;
  relationship_type: string;
  notes?: string;
}

/** The statuses a decision can be created with. Others come later, through Change status. */
export type CreatableStatus = 'proposed' | 'accepted';

export interface CreateDecisionRequest {
  title: string;
  context: string;
  decision: string;
  status: CreatableStatus;
  consequences: string;
  infrastructure_ids?: number[];
  space_ids?: number[];
  owner_id?: number | null;
  owner_email?: string;
  decision_type?: string | null;
  supersedes_decision_id?: number;
  relationships?: DecisionRelationshipInput[];
  // Create even if a decision with this title was created a moment ago
  allow_duplicate?: boolean;
  change_reason?: string;
}

/**
 * An edit. The status is not part of it: it is changed with changeStatus().
 * Text fields are left out when the decision's text is locked.
 */
export interface UpdateDecisionRequest {
  title?: string;
  context?: string;
  decision?: string;
  consequences?: string;
  infrastructure_ids?: number[];
  space_ids?: number[];
  owner_id?: number | null;
  owner_email?: string;
  decision_type?: string | null;
  relationships?: DecisionRelationshipInput[];
  change_reason?: string;
}

@Injectable({
  providedIn: 'root'
})
export class DecisionService {
  private apiUrl = '/api/decisions';

  // Subject to notify components when decisions list needs refresh
  private refreshDecisions$ = new Subject<void>();

  // Observable that components can subscribe to
  readonly onRefreshNeeded$ = this.refreshDecisions$.asObservable();

  constructor(private http: HttpClient) {}

  // Call this to notify all subscribers to refresh their decisions list
  notifyRefreshNeeded(): void {
    this.refreshDecisions$.next();
  }

  getDecisions(): Observable<Decision[]> {
    return this.http.get<Decision[]>(this.apiUrl);
  }

  getDecision(id: number): Observable<Decision> {
    return this.http.get<Decision>(`${this.apiUrl}/${id}`);
  }

  getDecisionRelationshipCatalog(): Observable<DecisionRelationshipCatalog> {
    return this.http.get<DecisionRelationshipCatalog>('/api/decision-relationships/catalog');
  }

  getDecisionReferences(): Observable<DecisionReference[]> {
    return this.http.get<DecisionReference[]>(this.apiUrl);
  }

  /** Members of the caller's own tenant (id and display name) for the owner picker. */
  getTenantMembers(): Observable<TenantMember[]> {
    return this.http.get<TenantMember[]>('/api/tenant/members');
  }

  createDecision(decision: CreateDecisionRequest): Observable<Decision> {
    return this.http.post<Decision>(this.apiUrl, decision);
  }

  updateDecision(id: number, decision: UpdateDecisionRequest): Observable<Decision> {
    return this.http.put<Decision>(`${this.apiUrl}/${id}`, decision);
  }

  deleteDecision(id: number): Observable<void> {
    return this.http.delete<void>(`${this.apiUrl}/${id}`);
  }

  /** The statuses the signed-in user may create a decision with in their organisation. */
  getCreationRules(): Observable<CreationRules> {
    return this.http.get<CreationRules>(`${this.apiUrl}/creation-rules`);
  }

  /** What the signed-in user may do with the decision's status and text now. */
  getStatusRules(id: number): Observable<StatusRules> {
    return this.http.get<StatusRules>(`${this.apiUrl}/${id}/status-rules`);
  }

  /** Change the status (only to one of status_rules.allowed_statuses), with an optional note. */
  changeStatus(id: number, status: DecisionStatus, note?: string): Observable<StatusChangeResponse> {
    const body: { status: DecisionStatus; note?: string } = { status };
    if (note && note.trim()) {
      body.note = note.trim();
    }
    return this.http.post<StatusChangeResponse>(`${this.apiUrl}/${id}/status`, body);
  }

  /** Remove the supersedes link(s) pointing at this decision; it gets its earlier status back. */
  undoSupersede(id: number, note?: string): Observable<UndoSupersedeResponse> {
    const body: { note?: string } = {};
    if (note && note.trim()) {
      body.note = note.trim();
    }
    return this.http.post<UndoSupersedeResponse>(`${this.apiUrl}/${id}/undo-supersede`, body);
  }

  getDecisionHistory(id: number): Observable<DecisionHistory[]> {
    return this.http.get<DecisionHistory[]>(`${this.apiUrl}/${id}/history`);
  }

  /** The decision's comments, oldest first, each with `can_delete` for the signed-in person. */
  getComments(id: number): Observable<DecisionComment[]> {
    return this.http.get<DecisionComment[]>(`${this.apiUrl}/${id}/comments`);
  }

  /** Add a comment; the server answers with the comment (201) or { error, code } (400). */
  addComment(id: number, body: string): Observable<DecisionComment> {
    return this.http.post<DecisionComment>(`${this.apiUrl}/${id}/comments`, { body });
  }

  /** Delete a comment: its author, or an admin or steward (403 { error, code } otherwise). */
  deleteComment(id: number, commentId: number): Observable<{ message: string }> {
    return this.http.delete<{ message: string }>(`${this.apiUrl}/${id}/comments/${commentId}`);
  }
}
