-- The text changes the Word export makes to what pandoc read from the page
-- (pipeline/export_docx.py passes this with --lua-filter). It runs inside pandoc, on the
-- parsed document, and sees only what pandoc kept: it can name nothing outside the page.
--
--   * the skip link, which only a web page needs, goes;
--   * a figure with no picture in it (a picture left out, said in words) is written as
--     paragraphs: pandoc writes a figure as a one-cell table, a layout table for a screen
--     reader. Its words stay, the caption last;
--   * a footnote of the page (a `doc-footnote` block, and a mark that links to it, which the
--     export marks `data-rsnote`) is a real Word footnote: its words move to the mark, and the
--     block and its "Back to the text" link are not written. (Left as `doc-noteref`, the
--     reader makes the mark an empty note when the note stands after it, as it does.) A
--     second mark for the same note is its text with no link.

function Link(link)
  if link.classes:includes("skip-link") then
    return {}
  end
end

function Figure(figure)
  local has_picture = false
  figure:walk({
    Image = function()
      has_picture = true
    end,
  })
  if has_picture then
    -- Before pandoc 3.2 a figure's id is no Word bookmark, so a link to it led nowhere. The
    -- figure goes in a div that has the id, which every version writes as a bookmark (a span
    -- inside the figure would make pandoc write it as a one-cell layout table).
    if figure.identifier ~= "" then
      local name = figure.identifier
      figure.identifier = ""
      return pandoc.Div({ figure }, pandoc.Attr(name))
    end
    return nil
  end
  local blocks = pandoc.List(figure.content)
  for _, block in ipairs(figure.caption.long) do
    if block.t == "Plain" then
      block = pandoc.Para(block.content)
    end
    blocks:insert(block)
  end
  return blocks
end

local function is_role(element, role)
  return element.attributes["role"] == role
end

-- A note's blocks without its link back to the mark, and without the space before it.
local function note_blocks(div)
  local blocks = pandoc.Div(div.content):walk({
    Link = function(link)
      if is_role(link, "doc-backlink") then
        return {}
      end
    end,
  }).content
  local last = blocks[#blocks]
  if last and (last.t == "Para" or last.t == "Plain") then
    while #last.content > 0 and (last.content[#last.content].t == "Space" or last.content[#last.content].t == "SoftBreak") do
      last.content:remove()
    end
    blocks[#blocks] = last
  end
  return blocks
end

local function footnotes(doc)
  local bodies = {}
  doc:walk({
    Div = function(div)
      if div.identifier ~= "" and is_role(div, "doc-footnote") then
        bodies[div.identifier] = div
      end
    end,
  })
  if next(bodies) == nil then
    return doc
  end
  local used = {}
  doc = doc:walk({
    Link = function(link)
      local id = link.attributes["rsnote"] and link.target:match("^#(.+)$")
      if not id or not bodies[id] then
        return nil
      end
      if used[id] then
        return link.content
      end
      used[id] = true
      return pandoc.Note(note_blocks(bodies[id]))
    end,
  })
  return doc:walk({
    Div = function(div)
      if used[div.identifier] and is_role(div, "doc-footnote") then
        return {}
      end
    end,
  })
end

function Pandoc(doc)
  return footnotes(doc)
end
