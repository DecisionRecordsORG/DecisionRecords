import { AfterViewChecked, Directive, ElementRef, HostListener, Renderer2 } from '@angular/core';

/**
 * A menu item that is shown but does nothing, and says so to assistive technology.
 *
 * Material's own `disabled` takes the item out of the keyboard order of the
 * menu, so a keyboard user would never reach it nor hear why it is greyed out.
 * This keeps the item focusable (WAI-ARIA: disabled menu items stay focusable),
 * marks it aria-disabled="true" and swallows its activation, so the menu stays
 * open and nothing happens. Material binds aria-disabled="false" on the item;
 * this runs after that binding on every check and puts "true" back.
 */
@Directive({
  selector: '[appInertMenuItem]',
  standalone: true
})
export class InertMenuItemDirective implements AfterViewChecked {
  constructor(private host: ElementRef<HTMLElement>, private renderer: Renderer2) {}

  ngAfterViewChecked(): void {
    if (this.host.nativeElement.getAttribute('aria-disabled') !== 'true') {
      this.renderer.setAttribute(this.host.nativeElement, 'aria-disabled', 'true');
    }
  }

  @HostListener('click', ['$event'])
  onClick(event: Event): void {
    event.preventDefault();
    event.stopPropagation();
    // Keep focus in the open menu, so the arrow keys and Escape still work after a click
    this.host.nativeElement.focus();
  }
}
